from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .coordinator import EchoWallClockConfigEntry, EchoWallClockCoordinator, clock_store
from .hub import HUB, Hub

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    hass.data[HUB] = Hub(hass)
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
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EchoWallClockConfigEntry) -> bool:
    await entry.runtime_data.async_stop()
    await entry.runtime_data.hub.async_release()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: EchoWallClockConfigEntry) -> None:
    await clock_store(hass, entry).async_remove()


async def _options_updated(hass: HomeAssistant, entry: EchoWallClockConfigEntry) -> None:
    entry.runtime_data.reschedule()
