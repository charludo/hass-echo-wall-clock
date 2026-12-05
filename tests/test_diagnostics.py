from datetime import timedelta

from homeassistant.components.diagnostics import REDACTED
from homeassistant.util import dt as dt_util
from world import ADAPTER, ADAPTER_ADDRESS, add_entry, connect, module


async def test_diagnostics_show_the_state_without_addresses(hass, world, monkeypatch):
    monkeypatch.setattr(module("diagnostics"), "can_request_sniff", lambda: False)
    entry = await add_entry(hass, options={"ring_for": 30})
    await connect(hass, world)
    await entry.runtime_data.wall.set_alert(
        module("core.alerts").Kind.ALARM, dt_util.now() + timedelta(hours=1), alert_id="wake"
    )

    diagnostics = await module("diagnostics").async_get_config_entry_diagnostics(hass, entry)

    assert diagnostics["entry"] == {
        "data": {"address": REDACTED, "adapter": REDACTED},
        "options": {"ring_for": 30},
    }
    assert diagnostics["adapter_path"] == ADAPTER
    assert diagnostics["connected"] is True
    assert diagnostics["adapter_powered"] is True
    assert diagnostics["can_request_sniff"] is False
    state = diagnostics["state"]
    assert [a["alert_id"] for a in state["alerts"]] == ["wake"]
    assert state["info"]["serial"] == REDACTED and state["info"]["firmware"] == "102"
    assert ADAPTER_ADDRESS not in str(diagnostics)
