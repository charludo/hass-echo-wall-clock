from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .coordinator import EchoWallClockConfigEntry, EchoWallClockCoordinator, clock_store
from .hub import HUB, Hub
from .issues import clear_entry_issues
from .services import async_setup_services

PLATFORMS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR, Platform.SWITCH]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    hass.data[HUB] = Hub(hass)
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: EchoWallClockConfigEntry) -> bool:
    hub = hass.data[HUB]
    await hub.async_acquire()
    coordinator = EchoWallClockCoordinator(hass, entry, hub)
    try:
        await coordinator.async_start()
    except BaseException:
        await hub.async_release()
        raise
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EchoWallClockConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_stop()
    await entry.runtime_data.hub.async_release()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: EchoWallClockConfigEntry) -> None:
    clear_entry_issues(hass, entry)
    await clock_store(hass, entry).async_remove()


async def _options_updated(hass: HomeAssistant, entry: EchoWallClockConfigEntry) -> None:
    await entry.runtime_data.async_options_updated()
