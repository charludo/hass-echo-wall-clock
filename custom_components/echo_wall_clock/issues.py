from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN

NO_POWER_SAVING = "no_power_saving"
BLUEZ_ACCESS_DENIED = "bluez_access_denied"


def set_issue(
    hass: HomeAssistant,
    key: str,
    raised: bool,
    *,
    entry_id: str | None = None,
    placeholders: dict[str, str] | None = None,
) -> None:
    issue_id = key if entry_id is None else f"{key}_{entry_id}"
    if raised:
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=key,
            translation_placeholders=placeholders,
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
