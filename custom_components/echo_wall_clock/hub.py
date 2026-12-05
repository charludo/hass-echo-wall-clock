from __future__ import annotations

import asyncio
import logging

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.util.hass_dict import HassKey

from .bluetooth.bluez import Bluez, BluezAccessDenied, BluezError, ProfileTaken, sockets_supported
from .const import DOMAIN
from .issues import BLUEZ_ACCESS_DENIED, NO_POWER_SAVING, set_issue

_LOGGER = logging.getLogger(__name__)

# bluetoothd may claim its bus name before ProfileManager1 is ready.
REGISTER_RETRY = 10.0

HUB: HassKey[Hub] = HassKey(DOMAIN)


class Hub:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.bluez = Bluez()
        self._lock = asyncio.Lock()
        self._users = 0
        self._unwatch: CALLBACK_TYPE | None = None
        self._registration: asyncio.Task | None = None
        self._sniff_refused = False

    async def async_acquire(self) -> None:
        async with self._lock:
            if self._users == 0:
                await self._start()
            self._users += 1

    async def async_release(self) -> None:
        async with self._lock:
            self._users -= 1
            if self._users == 0:
                await self._stop()

    async def _start(self) -> None:
        if not sockets_supported():
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN, translation_key="no_bluetooth_sockets"
            )
        try:
            await self.bluez.connect()
        except BluezError as err:
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="no_bluez",
                translation_placeholders={"error": str(err)},
            ) from err
        self._unwatch = self.bluez.watch_restarts(self._restarted)
        if not await self._register_once():
            self._keep_registering(REGISTER_RETRY)

    async def _stop(self) -> None:
        self._cancel_registration()
        if self._unwatch:
            self._unwatch()
            self._unwatch = None
        await self.bluez.unregister_profile()
        self.bluez.close()
        self.report_sniff(True)
        set_issue(self.hass, BLUEZ_ACCESS_DENIED, False)

    async def _register_once(self) -> bool:
        try:
            await self.bluez.register_profile()
        except ProfileTaken as err:
            _LOGGER.debug("Another program publishes the Serial Port record, retrying: %s", err)
            set_issue(self.hass, BLUEZ_ACCESS_DENIED, False)
            return False
        except BluezError as err:
            _LOGGER.warning("Couldn't publish the Serial Port record, retrying: %s", err)
            set_issue(self.hass, BLUEZ_ACCESS_DENIED, isinstance(err, BluezAccessDenied))
            return False
        set_issue(self.hass, BLUEZ_ACCESS_DENIED, False)
        return True

    def _keep_registering(self, delay: float = 0.0) -> None:
        self._cancel_registration()
        self._registration = self.hass.async_create_task(self._register(delay), eager_start=True)

    async def _register(self, delay: float) -> None:
        while True:
            if delay:
                await asyncio.sleep(delay)
            if await self._register_once():
                return
            delay = REGISTER_RETRY

    @callback
    def _restarted(self) -> None:
        self._keep_registering()

    def _cancel_registration(self) -> None:
        if self._registration:
            self._registration.cancel()
            self._registration = None

    @callback
    def report_sniff(self, works: bool) -> None:
        refused = not works
        if refused == self._sniff_refused:
            return
        self._sniff_refused = refused
        set_issue(self.hass, NO_POWER_SAVING, refused)
