from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Protocol

from . import protocol
from .alerts import Alert, ClockState, Kind
from .protocol import Framer

_LOGGER = logging.getLogger(__name__)

TIME_SYNC_EVERY = timedelta(minutes=30)
DISCOVER_TIMEOUT = 5.0
# A gap after Discover before the rest, as an Echo leaves one.
SETTLE = 0.2


class Link(Protocol):
    async def send(self, data: bytes) -> None: ...

    async def recv(self) -> bytes: ...  # b"" once the link is closed

    def close(self) -> None: ...


Opener = Callable[[], Awaitable[Link]]


class WallClock:
    def __init__(
        self,
        state: ClockState,
        now: Callable[[], datetime],
        on_change: Callable[[], None] = lambda: None,
        time_sync_every: timedelta = TIME_SYNC_EVERY,
        discover_timeout: float = DISCOVER_TIMEOUT,
        settle: float = SETTLE,
    ) -> None:
        self.state = state
        self._now = now
        self._on_change = on_change
        self._time_sync_every = time_sync_every
        self._discover_timeout = discover_timeout
        self._settle = settle
        self._link: Link | None = None
        self._framer = Framer()
        self._send_lock = asyncio.Lock()

    @property
    def connected(self) -> bool:
        return self._link is not None

    async def set_alert(
        self, kind: Kind, at: datetime, alert_id: str | None = None, label: str | None = None
    ) -> Alert:
        kind = Kind(kind)
        if at.tzinfo is None:
            raise ValueError("naive datetime")
        previous = self.state.alerts.get(alert_id) if alert_id else None
        token = previous.token if previous else self.state.new_token()
        alert = Alert(
            alert_id or token,
            token,
            kind,
            at,
            label if label is not None else (previous and previous.label),
        )
        self.state.alerts[alert.alert_id] = alert
        self.state.pending_deletes.discard(token)
        if previous and previous.kind != kind:
            await self._send(protocol.delete_alert(token))
        await self._send(protocol.set_alert(token, kind, at))
        self._changed()
        return alert

    async def move_alert(self, alert_id: str, at: datetime) -> Alert:
        alert = self.state.alerts.get(alert_id)
        if alert is None:
            raise KeyError(alert_id)
        return await self.set_alert(alert.kind, at, alert_id)

    async def cancel_alert(self, alert_id: str) -> bool:
        alert = self.state.alerts.pop(alert_id, None)
        if alert is None:
            return False
        if not await self._send(protocol.delete_alert(alert.token)):
            self.state.pending_deletes.add(alert.token)
        self._changed()
        return True

    async def cancel_all(self, kind: Kind | None = None) -> list[str]:
        ids = [i for i, a in self.state.alerts.items() if kind is None or a.kind == kind]
        for alert_id in ids:
            await self.cancel_alert(alert_id)
        return ids

    async def set_indicator(self, on: bool) -> None:
        self.state.indicator = on
        await self._send(protocol.set_indicator() if on else protocol.clear_indicator())
        self._changed()

    async def sync_time(self) -> bool:
        return await self._send(protocol.time_info(self._now()))

    def expire(self, older_than: timedelta) -> list[Alert]:
        # Not sent to the clock: it has stopped ringing on its own by then.
        cutoff = self._now() - older_than
        gone = [a for a in self.state.alerts.values() if a.at < cutoff]
        for alert in gone:
            del self.state.alerts[alert.alert_id]
        if gone:
            self._changed()
        return gone

    def disconnect(self) -> None:
        if self._link is not None:
            self._link.close()

    async def run_session(self, open_link: Opener) -> None:
        link = await open_link()
        self._framer = Framer()
        rx = Framer()
        inbox: asyncio.Queue[bytes] = asyncio.Queue()

        async def reader() -> None:
            while data := await link.recv():
                for message in rx.feed(data):
                    inbox.put_nowait(message)

        reading = asyncio.create_task(reader())
        self._link = link
        try:
            await self._send(protocol.discover())
            await self._await_discovery(inbox, reading)
            await asyncio.sleep(self._settle)
            await self._replay()
            self._changed()
            await self._stay(inbox, reading)
        finally:
            self._link = None
            reading.cancel()
            with contextlib.suppress(asyncio.CancelledError, OSError):
                await reading
            link.close()
            self._changed()

    async def _await_discovery(self, inbox: asyncio.Queue[bytes], reading: asyncio.Task) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._discover_timeout
        while (left := deadline - loop.time()) > 0:
            message = await self._next(inbox, reading, left)
            if message is None:
                break
            if protocol.header(message) == ("Alexa.Discovery", "Discover.Response"):
                try:
                    self.state.info = protocol.parse_discover_response(message)
                except protocol.ProtocolError as err:
                    _LOGGER.debug("Unreadable Discover.Response: %s", err)
                return
        _LOGGER.debug("No Discover.Response; carrying on")

    async def _replay(self) -> None:
        await self.sync_time()
        for token in sorted(self.state.pending_deletes):
            await self._send(protocol.delete_alert(token))
        self.state.pending_deletes.clear()
        for alert in sorted(self.state.alerts.values(), key=lambda a: a.at):
            await self._send(protocol.set_alert(alert.token, alert.kind, alert.at))
        await self._send(
            protocol.set_indicator() if self.state.indicator else protocol.clear_indicator()
        )

    async def _stay(self, inbox: asyncio.Queue[bytes], reading: asyncio.Task) -> None:
        period = self._time_sync_every.total_seconds()
        while True:
            message = await self._next(inbox, reading, period)
            if message is None:
                if reading.done():
                    return
                await self.sync_time()
                continue
            _LOGGER.debug("From the clock: %s", protocol.header(message))

    @staticmethod
    async def _next(
        inbox: asyncio.Queue[bytes], reading: asyncio.Task, timeout: float
    ) -> bytes | None:
        getting = asyncio.ensure_future(inbox.get())
        done, _ = await asyncio.wait(
            {getting, reading}, timeout=timeout, return_when="FIRST_COMPLETED"
        )
        if getting in done:
            return getting.result()
        getting.cancel()
        return None

    async def _send(self, message: bytes) -> bool:
        link = self._link
        if link is None:
            return False
        try:
            async with self._send_lock:
                await link.send(self._framer.frame(message))
        except OSError as err:
            _LOGGER.debug("Send failed: %s", err)
            return False
        return True

    def _changed(self) -> None:
        try:
            self._on_change()
        except Exception:  # a listener's problem must not end the session
            _LOGGER.exception("Change listener failed")
