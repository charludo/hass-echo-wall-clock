from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import EchoWallClockCoordinator


class EchoWallClockEntity(CoordinatorEntity[EchoWallClockCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: EchoWallClockCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, coordinator.address)})
