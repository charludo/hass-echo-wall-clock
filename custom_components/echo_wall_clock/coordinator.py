from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime, timedelta
from functools import partial

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .bluetooth.bluez import AdapterMissing, BluezError
from .bluetooth.rfcomm import RfcommLink, SocketsBlocked, open_link
from .bluetooth.sniff import request_sniff
from .const import (
    CONF_ADAPTER,
    CONF_ADDRESS,
    CONF_RING_FOR,
    DEFAULT_RING_FOR,
    DOMAIN,
    EVENT_ALERT_DUE,
    EVENT_ALERT_ENDED,
    STORAGE_VERSION,
    EndReason,
)
from .core.alerts import Alert, ClockState, Kind
from .core.protocol import GadgetInfo
from .core.session import WallClock
from .hub import Hub
from .issues import (
    ADAPTER_MISSING,
    BLUETOOTH_SOCKETS_BLOCKED,
    CLOCK_NOT_PAIRED,
    clear_entry_issues,
    set_issue,
)
from .mirror import Mirror

_LOGGER = logging.getLogger(__name__)

# Lets the clock finish its own disconnect before the next session starts.
SESSION_PAUSE = 1.0
# A clock BlueZ still reports connected after its session ended (or failed to open) is tried again.
RECONNECT_DELAY = 30.0
# bluetoothd claims its bus name before it has loaded the paired devices: only an unpaired
# clock that is still missing at the last check is reported.
RESTART_CHECKS = (5.0, 30.0)

type EchoWallClockConfigEntry = ConfigEntry[EchoWallClockCoordinator]


def clock_store(hass: HomeAssistant, entry: ConfigEntry) -> Store[dict]:
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}", private=True)


class EchoWallClockCoordinator(DataUpdateCoordinator[ClockState]):
    config_entry: EchoWallClockConfigEntry

    def __init__(self, hass: HomeAssistant, entry: EchoWallClockConfigEntry, hub: Hub) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=f"{DOMAIN} {entry.title}")
        self.hub = hub
        self.address: str = entry.data[CONF_ADDRESS]
        self.adapter_address: str = entry.data[CONF_ADAPTER]
        self.adapter_path = ""
        self.adapter_powered: bool | None = None
        self.device_id = ""
        self.wall = WallClock(ClockState(), dt_util.now, self._changed)
        self._store = clock_store(hass, entry)
        self._wake = asyncio.Event()
        self._serving: asyncio.Task | None = None
        self._unsubs: list[CALLBACK_TYPE] = []
        self._timers: dict[str, CALLBACK_TYPE] = {}
        self._announced: dict[str, datetime] = {}
        self._gadget: GadgetInfo | None = None
        self.mirror = Mirror(self)

    @property
    def ring_for(self) -> timedelta:
        return timedelta(seconds=self.config_entry.options.get(CONF_RING_FOR, DEFAULT_RING_FOR))

    @property
    def connected(self) -> bool:
        return self.wall.connected

    def alerts(self, kind: Kind | None = None) -> list[Alert]:
        found = (a for a in self.wall.state.alerts.values() if kind is None or a.kind == kind)
        return sorted(found, key=lambda a: a.at)

    def view(self, alert: Alert) -> dict:
        return {**alert.as_dict(), "ringing": alert.at <= dt_util.now()}

    async def async_start(self) -> None:
        try:
            self.adapter_path = await self.hub.bluez.adapter_path(self.adapter_address)
        except BluezError as err:
            set_issue(
                self.hass, ADAPTER_MISSING, isinstance(err, AdapterMissing), self.config_entry
            )
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="no_adapter",
                translation_placeholders={"adapter": self.adapter_address},
            ) from err
        set_issue(self.hass, ADAPTER_MISSING, False, self.config_entry)
        await self._check_pairing()
        await self._refresh_powered()
        stored = await self._store.async_load()
        self.wall.state = ClockState.from_dict(stored) if stored else ClockState()
        self._create_device()
        for alert in self.wall.expire(self.ring_for):
            self._fire(EVENT_ALERT_ENDED, alert, EndReason.EXPIRED)
        self._unsubs = [
            self.hub.bluez.watch_connected(self.adapter_path, self.address, self._link_changed),
            self.hub.bluez.watch_paired(self.adapter_path, self.address, self._paired_changed),
            self.hub.bluez.watch_powered(self.adapter_path, self._powered_changed),
            self.hub.bluez.watch_restarts(self._bluetoothd_restarted),
        ]
        self.reschedule()
        self.async_set_updated_data(self.wall.state)
        self._wake.set()
        self._serving = self.config_entry.async_create_background_task(
            self.hass, self._serve(), f"{DOMAIN} {self.address}", eager_start=True
        )
        await self.mirror.async_start()

    async def async_stop(self) -> None:
        self.mirror.stop()
        if self._serving:
            self._serving.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._serving
        for unsub in [*self._unsubs, *self._timers.values()]:
            unsub()
        self._timers.clear()
        clear_entry_issues(self.hass, self.config_entry)
        await self._store.async_save(self.wall.state.as_dict())

    async def async_options_updated(self) -> None:
        self.reschedule()
        await self.mirror.async_restart()

    @callback
    def _bluetoothd_restarted(self) -> None:
        self._wake.set()
        self.config_entry.async_create_background_task(
            self.hass, self._recheck_after_restart(), f"{DOMAIN} {self.address} pairing"
        )

    async def _recheck_after_restart(self) -> None:
        for number, delay in enumerate(RESTART_CHECKS, 1):
            await asyncio.sleep(delay)
            await self._refresh_powered()
            if await self._check_pairing(final=number == len(RESTART_CHECKS)):
                return

    @callback
    def _powered_changed(self, powered: bool | None) -> None:
        self.adapter_powered = powered
        self.async_update_listeners()

    async def _refresh_powered(self) -> None:
        try:
            powered = await self.hub.bluez.is_powered(self.adapter_path)
        except BluezError as err:
            _LOGGER.debug("Couldn't read whether the adapter is powered: %s", err)
            powered = None
        self._powered_changed(powered)

    @callback
    def _paired_changed(self, paired: bool) -> None:
        set_issue(self.hass, CLOCK_NOT_PAIRED, not paired, self.config_entry)

    async def _check_pairing(self, final: bool = True) -> bool:
        try:
            paired = await self.hub.bluez.is_paired(self.adapter_path, self.address)
        except BluezError as err:
            _LOGGER.debug("Couldn't check the pairing with %s: %s", self.address, err)
            return False
        if paired or final:
            self._paired_changed(paired)
        return paired

    @callback
    def _link_changed(self, up: bool) -> None:
        if up:
            self._wake.set()
        else:
            self.wall.disconnect()

    async def _serve(self) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            if not await self.hub.bluez.is_connected(self.adapter_path, self.address):
                continue
            try:
                await self.wall.run_session(self._open_link)
            except OSError as err:
                _LOGGER.debug("Session with %s ended: %s", self.address, err)
                if isinstance(err, SocketsBlocked):
                    set_issue(self.hass, BLUETOOTH_SOCKETS_BLOCKED, True, self.config_entry)
            await asyncio.sleep(SESSION_PAUSE)
            if await self.hub.bluez.is_connected(self.adapter_path, self.address):
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), RECONNECT_DELAY)
                self._wake.set()

    async def _open_link(self) -> RfcommLink:
        on_idle = partial(request_sniff, self.adapter_path, self.address, self.hub.report_sniff)
        link = await open_link(self.address, self.adapter_address, on_idle)
        set_issue(self.hass, BLUETOOTH_SOCKETS_BLOCKED, False, self.config_entry)
        return link

    @callback
    def _changed(self) -> None:
        self._store.async_delay_save(self.wall.state.as_dict, 1)
        self.reschedule()
        self._update_device()
        self.async_set_updated_data(self.wall.state)

    def _create_device(self) -> None:
        info = self._gadget = self.wall.state.info
        gadget = (
            {"serial_number": info.serial or None, "sw_version": info.firmware or None}
            if info
            else {}
        )
        device = dr.async_get(self.hass).async_get_or_create(
            config_entry_id=self.config_entry.entry_id,
            identifiers={(DOMAIN, self.address)},
            connections={(dr.CONNECTION_BLUETOOTH, self.address)},
            manufacturer="Amazon",
            model="Echo Wall Clock",
            name=self.config_entry.title,
            **gadget,
        )
        self.device_id = device.id

    def _update_device(self) -> None:
        info = self.wall.state.info
        if info is None or info == self._gadget:
            return
        self._gadget = info
        dr.async_get(self.hass).async_update_device(
            self.device_id,
            serial_number=info.serial or None,
            sw_version=info.firmware or None,
        )

    @callback
    def reschedule(self) -> None:
        alerts = self.wall.state.alerts
        self._announced = {
            alert_id: at
            for alert_id, at in self._announced.items()
            if alert_id in alerts and alerts[alert_id].at == at
        }
        for unsub in self._timers.values():
            unsub()
        self._timers = {
            alert_id: async_track_point_in_time(
                self.hass,
                partial(self._timer_fired, alert_id),
                alert.at + self.ring_for if alert_id in self._announced else alert.at,
            )
            for alert_id, alert in alerts.items()
        }

    @callback
    def _timer_fired(self, alert_id: str, _now: datetime) -> None:
        self._timers.pop(alert_id, None)
        alert = self.wall.state.alerts.get(alert_id)
        if alert is None:
            return
        if alert_id in self._announced:
            self.config_entry.async_create_task(
                self.hass,
                self.async_cancel(alert_id, EndReason.TIMEOUT),
                eager_start=True,
            )
            return
        self._announced[alert_id] = alert.at
        self._fire(EVENT_ALERT_DUE, alert)
        self.reschedule()
        self.async_update_listeners()

    def _fire(self, event: str, alert: Alert, reason: EndReason | None = None) -> None:
        data = {**alert.as_dict(), "address": self.address, "device_id": self.device_id}
        if reason:
            data["reason"] = reason.value
        self.hass.bus.async_fire(event, data)

    def _ringing(self) -> dict[str, Alert]:
        alerts = self.wall.state.alerts
        return {alert_id: alerts[alert_id] for alert_id in self._announced if alert_id in alerts}

    async def async_cancel(
        self, alert_id: str, reason: EndReason = EndReason.CANCELLED
    ) -> Alert | None:
        alert = self.wall.state.alerts.get(alert_id)
        if alert is None:
            return None
        was_ringing = alert_id in self._announced
        await self.wall.cancel_alert(alert_id)
        if was_ringing:
            self._fire(EVENT_ALERT_ENDED, alert, reason)
        return alert

    async def async_cancel_all(self, kind: Kind | None = None) -> list[str]:
        ringing = self._ringing()
        cancelled = await self.wall.cancel_all(kind)
        for alert_id in cancelled:
            if alert_id in ringing:
                self._fire(EVENT_ALERT_ENDED, ringing[alert_id], EndReason.CANCELLED)
        return cancelled
