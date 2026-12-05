from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .bluetooth.sniff import can_request_sniff
from .const import CONF_ADAPTER, CONF_ADDRESS
from .coordinator import EchoWallClockConfigEntry

TO_REDACT = {CONF_ADDRESS, CONF_ADAPTER, "serial"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: EchoWallClockConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    return async_redact_data(
        {
            "entry": {"data": dict(entry.data), "options": dict(entry.options)},
            "adapter_path": coordinator.adapter_path,
            "adapter_powered": coordinator.adapter_powered,
            "connected": coordinator.connected,
            "can_request_sniff": await hass.async_add_executor_job(can_request_sniff),
            "state": coordinator.wall.state.as_dict(),
        },
        TO_REDACT,
    )
