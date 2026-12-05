from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.components.timer.const import STATUS_ACTIVE, TimerEntityStateAttribute
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import (
    CONF_MIRROR_TIMERS,
    CONF_MIRROR_VOICE_TIMERS,
    DEFAULT_MIRROR_TIMERS,
    DEFAULT_MIRROR_VOICE_TIMERS,
)
from .core.alerts import Kind

if TYPE_CHECKING:
    from homeassistant.components.intent.timers import TimerInfo, TimerManager

    from .coordinator import EchoWallClockCoordinator

_LOGGER = logging.getLogger(__name__)

HELPER_PREFIX = "timer:"
VOICE_PREFIX = "voice:"
PREFIXES = (HELPER_PREFIX, VOICE_PREFIX)
ENDED_EVENTS = ("cancelled", "finished")
# Timers come as an end time computed from "now"; event latency moves it a little.
TOLERANCE = timedelta(seconds=2)

type Wanted = tuple[datetime, str | None] | None
type VoiceListener = Callable[[str, TimerInfo], None]


class Mirror:
    def __init__(self, coordinator: EchoWallClockCoordinator) -> None:
        self.coordinator = coordinator
        self.hass = coordinator.hass
        self._unsubs: list[CALLBACK_TYPE] = []
        self._lock = asyncio.Lock()

    async def async_start(self) -> None:
        options = self.coordinator.config_entry.options
        wanted: dict[str, Wanted] = {}
        if options.get(CONF_MIRROR_TIMERS, DEFAULT_MIRROR_TIMERS):
            self._unsubs.append(
                self.hass.bus.async_listen(
                    EVENT_STATE_CHANGED, self._helper_changed, event_filter=_is_timer_helper
                )
            )
            for state in self.hass.states.async_all("timer"):
                wanted[HELPER_PREFIX + state.entity_id] = self._from_helper(state)
        if options.get(CONF_MIRROR_VOICE_TIMERS, DEFAULT_MIRROR_VOICE_TIMERS) and (
            voice := voice_timers(self.hass)
        ):
            self._unsubs.append(voice.listen(self._voice_changed))
            for timer in voice.manager.timers.values():
                if not timer.conversation_command:
                    wanted[VOICE_PREFIX + timer.id] = self._from_voice(timer)

        async with self._lock:
            mirrored = [k for k in self.coordinator.wall.state.alerts if k.startswith(PREFIXES)]
            for key in mirrored:
                if key not in wanted:
                    await self._apply(key, None)
            for key, want in wanted.items():
                await self._apply(key, want)

    @callback
    def stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()

    async def async_restart(self) -> None:
        self.stop()
        await self.async_start()

    @callback
    def _helper_changed(self, event: Event[EventStateChangedData]) -> None:
        state = event.data["new_state"]
        self._update(
            HELPER_PREFIX + event.data["entity_id"], self._from_helper(state) if state else None
        )

    @callback
    def _voice_changed(self, event_type: str, timer: TimerInfo) -> None:
        if timer.conversation_command:
            return
        want = None if event_type in ENDED_EVENTS else self._from_voice(timer)
        self._update(VOICE_PREFIX + timer.id, want)

    @callback
    def _update(self, key: str, want: Wanted) -> None:
        self.coordinator.config_entry.async_create_task(
            self.hass, self._apply_in_order(key, want), f"echo_wall_clock mirror {key}"
        )

    async def _apply_in_order(self, key: str, want: Wanted) -> None:
        async with self._lock:
            await self._apply(key, want)

    async def _apply(self, key: str, want: Wanted) -> None:
        alert = self.coordinator.wall.state.alerts.get(key)
        now = dt_util.now()
        if want is None:
            # A finished timer is gone at its source right away; on the clock it
            # rings for "Ring for" like any due alert.
            if alert is not None and alert.at > now + TOLERANCE:
                await self.coordinator.async_cancel(key)
            return
        at, label = want
        if at <= now:
            return
        if alert is None or abs(alert.at - at) > TOLERANCE:
            await self.coordinator.wall.set_alert(Kind.TIMER, at, key, label)

    def _in_room(self, area_id: str | None) -> bool:
        device = dr.async_get(self.hass).async_get(self.coordinator.device_id)
        room = device.area_id if device else None
        return room is None or area_id is None or area_id == room

    def _from_helper(self, state: State) -> Wanted:
        if state.state != STATUS_ACTIVE:
            return None
        at = dt_util.parse_datetime(
            state.attributes.get(TimerEntityStateAttribute.FINISHES_AT) or ""
        )
        entry = er.async_get(self.hass).async_get(state.entity_id)
        if at is None or not self._in_room(entry.area_id if entry else None):
            return None
        return dt_util.as_local(at), state.name

    def _from_voice(self, timer: TimerInfo) -> Wanted:
        if not timer.is_active or not self._in_room(timer.area_id):
            return None
        return dt_util.now() + timedelta(seconds=timer.seconds_left), timer.name


@callback
def _is_timer_helper(data: EventStateChangedData) -> bool:
    return data["entity_id"].startswith("timer.")


class _ListeningHandlers(dict):
    # HA tells only the satellite that set a voice timer about it, through its
    # handler in this table, and fires no event. Every handler HA looks up here
    # also tells our listeners.
    is_echo_wall_clock = True

    def __init__(self, handlers: dict) -> None:
        super().__init__(handlers)
        self.listeners: list[VoiceListener] = []

    def __getitem__(self, device_id: str) -> Callable[[str, TimerInfo], None]:
        handler = super().__getitem__(device_id)

        def handle(event_type: str, timer: TimerInfo) -> None:
            handler(event_type, timer)
            for listener in list(self.listeners):
                try:
                    listener(event_type, timer)
                except Exception:
                    _LOGGER.exception("Mirroring voice timer %s failed", timer.id)

        return handle


class VoiceTimers:
    def __init__(self, manager: TimerManager, handlers: _ListeningHandlers) -> None:
        self.manager = manager
        self.handlers = handlers

    def listen(self, listener: VoiceListener) -> CALLBACK_TYPE:
        self.handlers.listeners.append(listener)
        return lambda: self.handlers.listeners.remove(listener)


def voice_timers(hass: HomeAssistant) -> VoiceTimers | None:
    # Private HA structure: if it differs, voice timers are quietly not mirrored.
    try:
        from homeassistant.components.intent.const import TIMER_DATA
    except ImportError:
        return None
    manager = hass.data.get(TIMER_DATA)
    if not isinstance(getattr(manager, "handlers", None), dict) or not isinstance(
        getattr(manager, "timers", None), dict
    ):
        return None
    if not getattr(manager.handlers, "is_echo_wall_clock", False):
        manager.handlers = _ListeningHandlers(manager.handlers)
    return VoiceTimers(manager, manager.handlers)
