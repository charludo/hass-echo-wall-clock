from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import ATTR_ALERTS
from .coordinator import EchoWallClockConfigEntry, EchoWallClockCoordinator
from .core.alerts import Kind
from .entity import EchoWallClockEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EchoWallClockConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(NextAlertSensor(entry.runtime_data, kind) for kind in Kind)


class NextAlertSensor(EchoWallClockEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: EchoWallClockCoordinator, kind: Kind) -> None:
        super().__init__(coordinator, f"next_{kind}")
        self._kind = kind

    @property
    def native_value(self) -> datetime | None:
        alerts = self.coordinator.alerts(self._kind)
        return alerts[0].at if alerts else None

    @property
    def extra_state_attributes(self) -> dict:
        return {
            ATTR_ALERTS: [self.coordinator.view(a) for a in self.coordinator.alerts(self._kind)]
        }
