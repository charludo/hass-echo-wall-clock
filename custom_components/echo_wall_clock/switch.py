from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import EchoWallClockConfigEntry
from .entity import EchoWallClockEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EchoWallClockConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([IndicatorSwitch(entry.runtime_data, "indicator")])


class IndicatorSwitch(EchoWallClockEntity, SwitchEntity):
    @property
    def is_on(self) -> bool:
        return self.coordinator.data.indicator

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.wall.set_indicator(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.wall.set_indicator(False)
