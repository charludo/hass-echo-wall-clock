from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN

NO_POWER_SAVING = "no_power_saving"
BLUEZ_ACCESS_DENIED = "bluez_access_denied"
BLUETOOTH_SOCKETS_BLOCKED = "bluetooth_sockets_blocked"
ADAPTER_MISSING = "adapter_missing"
CLOCK_NOT_PAIRED = "clock_not_paired"
ENTRY_ISSUES = (BLUETOOTH_SOCKETS_BLOCKED, ADAPTER_MISSING, CLOCK_NOT_PAIRED)


def _issue_id(key: str, entry: ConfigEntry | None) -> str:
    return key if entry is None else f"{key}_{entry.entry_id}"


def set_issue(
    hass: HomeAssistant, key: str, raised: bool, entry: ConfigEntry | None = None
) -> None:
    if raised:
        ir.async_create_issue(
            hass,
            DOMAIN,
            _issue_id(key, entry),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=key,
            translation_placeholders={"clock": entry.title} if entry else None,
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, _issue_id(key, entry))


def clear_entry_issues(hass: HomeAssistant, entry: ConfigEntry) -> None:
    for key in ENTRY_ISSUES:
        set_issue(hass, key, False, entry)
