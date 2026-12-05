from datetime import timedelta

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from world import ADDRESS, add_entry, connect, module, until

CONNECTED = "binary_sensor.echowallclk0be_connected"
NEXT_TIMER = "sensor.echowallclk0be_next_timer"
INDICATOR = "switch.echowallclk0be_notification_indicator"
SYNC_TIME = "button.echowallclk0be_sync_time"


async def test_entities_are_registered_under_the_clocks_address(hass, world):
    await add_entry(hass)
    registry = er.async_get(hass)
    unique_ids = {
        entry.entity_id: entry.unique_id
        for entry in er.async_entries_for_config_entry(
            registry, hass.config_entries.async_entries("echo_wall_clock")[0].entry_id
        )
    }
    assert unique_ids == {
        CONNECTED: f"{ADDRESS}_connected",
        NEXT_TIMER: f"{ADDRESS}_next_timer",
        "sensor.echowallclk0be_next_alarm": f"{ADDRESS}_next_alarm",
        "sensor.echowallclk0be_next_reminder": f"{ADDRESS}_next_reminder",
        INDICATOR: f"{ADDRESS}_indicator",
        SYNC_TIME: f"{ADDRESS}_sync_time",
    }


async def test_connected_follows_the_link(hass, world):
    await add_entry(hass)
    assert hass.states.get(CONNECTED).state == "off"
    await connect(hass, world)
    assert hass.states.get(CONNECTED).state == "on"
    world.link_down()
    await until(lambda: hass.states.get(CONNECTED).state == "off")


async def test_next_alert_sensors_list_their_kind(hass, world):
    coordinator = (await add_entry(hass)).runtime_data
    assert hass.states.get(NEXT_TIMER).state == "unknown"

    kinds = module("core.alerts").Kind
    soon = dt_util.now().replace(microsecond=0) + timedelta(hours=1)
    later = soon + timedelta(hours=1)
    await coordinator.wall.set_alert(kinds.TIMER, later, alert_id="late")
    await coordinator.wall.set_alert(kinds.TIMER, soon, alert_id="soon", label="Tea")
    await coordinator.wall.set_alert(kinds.ALARM, later, alert_id="wake")
    await hass.async_block_till_done()

    state = hass.states.get(NEXT_TIMER)
    assert dt_util.parse_datetime(state.state) == soon
    assert [a["alert_id"] for a in state.attributes["alerts"]] == ["soon", "late"]
    assert state.attributes["alerts"][0]["label"] == "Tea"
    assert not state.attributes["alerts"][0]["ringing"]
    assert len(hass.states.get("sensor.echowallclk0be_next_alarm").attributes["alerts"]) == 1

    await coordinator.async_cancel_all(kinds.TIMER)
    await hass.async_block_till_done()
    assert hass.states.get(NEXT_TIMER).state == "unknown"


async def test_a_sensor_shows_when_its_alert_rings(hass, world):
    coordinator = (await add_entry(hass)).runtime_data
    at = dt_util.now() + timedelta(seconds=1)
    await coordinator.wall.set_alert(module("core.alerts").Kind.TIMER, at)
    await until(lambda: hass.states.get(NEXT_TIMER).attributes["alerts"][0]["ringing"], timeout=4)


async def test_indicator_and_sync_time(hass, world):
    coordinator = (await add_entry(hass)).runtime_data
    assert hass.states.get(SYNC_TIME).state == STATE_UNAVAILABLE

    clock = await connect(hass, world)
    await hass.services.async_call("switch", "turn_on", {"entity_id": INDICATOR}, blocking=True)
    assert clock.names()[-1] == "Notifications/SetIndicator"
    assert hass.states.get(INDICATOR).state == "on"
    assert coordinator.wall.state.indicator

    before = len(clock.time_infos())
    await hass.services.async_call("button", "press", {"entity_id": SYNC_TIME}, blocking=True)
    assert len(clock.time_infos()) == before + 1

    await hass.services.async_call("switch", "turn_off", {"entity_id": INDICATOR}, blocking=True)
    assert clock.names()[-1] == "Notifications/ClearIndicator"


async def test_connected_shows_whether_the_adapter_is_powered(hass, world):
    await add_entry(hass)
    assert hass.states.get(CONNECTED).attributes["adapter_powered"] is True

    world.set_powered(False)
    await hass.async_block_till_done()
    assert hass.states.get(CONNECTED).attributes["adapter_powered"] is False

    world.set_powered(True)
    await hass.async_block_till_done()
    assert hass.states.get(CONNECTED).attributes["adapter_powered"] is True


async def test_the_power_is_read_again_after_bluetoothd_restarts(hass, world):
    await add_entry(hass)
    world.adapters[0].powered = False
    world.restart_bluetoothd()
    await until(lambda: hass.states.get(CONNECTED).attributes["adapter_powered"] is False)


async def test_an_unreadable_power_state_is_unknown(hass, world, monkeypatch):
    async def unreadable(adapter):
        raise world.error("Get: no reply")

    monkeypatch.setattr(world.bluez, "is_powered", unreadable)
    await add_entry(hass)
    assert hass.states.get(CONNECTED).attributes["adapter_powered"] is None
