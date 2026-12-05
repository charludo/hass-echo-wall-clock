"""One clock's sessions, due alerts and persistence, on a real core."""

import asyncio
from datetime import timedelta

from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from world import ADAPTER_ADDRESS, ADDRESS, add_entry, connect, events, module, until


async def test_connects_when_the_clock_comes_and_updates_the_device(hass, world):
    entry = await add_entry(hass)
    coordinator = entry.runtime_data
    assert not coordinator.connected

    clock = await connect(hass, world)
    assert clock.names()[:2] == [
        "Alexa.Discovery/Discover",
        "Alexa.Gadget.StateListener/StateUpdate",
    ]
    assert coordinator.connected
    device = dr.async_get(hass).async_get(coordinator.device_id)
    assert (device.serial_number, device.sw_version) == ("G0TEST", "102")

    world.link_down()
    await until(lambda: not coordinator.connected)

    # And back: the clock is brought up to date again.
    world.clocks.clear()
    await connect(hass, world)


async def test_the_session_ends_when_bluez_reports_the_clock_disconnected(hass, world):
    entry = await add_entry(hass)
    await connect(hass, world)
    world.report_disconnected()
    await until(lambda: not entry.runtime_data.connected)
    assert world.links[0][1].closed


async def test_a_clock_that_is_already_connected_is_picked_up_at_start(hass, world):
    world.connected[ADDRESS] = True
    entry = await add_entry(hass)
    await until(lambda: entry.runtime_data.connected)


async def test_a_session_starts_after_bluetoothd_restarts(hass, world):
    entry = await add_entry(hass)
    world.connected[ADDRESS] = True
    world.restart_bluetoothd()
    await until(lambda: entry.runtime_data.connected)
    assert world.profile


async def test_changes_while_away_reach_the_clock_later(hass, world):
    coordinator = (await add_entry(hass)).runtime_data
    now = dt_util.now()
    kept = await coordinator.wall.set_alert(
        module("core.alerts").Kind.TIMER, now + timedelta(hours=1)
    )
    gone = await coordinator.wall.set_alert(
        module("core.alerts").Kind.TIMER, now + timedelta(hours=2)
    )
    await coordinator.async_cancel(gone.alert_id)

    clock = await connect(hass, world)
    assert [a[0] for a in clock.alerts_sent()] == [kept.token]
    assert clock.deletes_sent() == [gone.token]


async def test_due_alert_rings_then_ends(hass, world):
    coordinator = (await add_entry(hass, options={"ring_for": 1})).runtime_data
    clock = await connect(hass, world)
    due, ended = events(hass, "alert_due"), events(hass, "alert_ended")

    alert = await coordinator.wall.set_alert(
        module("core.alerts").Kind.TIMER, dt_util.now() + timedelta(seconds=1), label="Tea"
    )
    await until(lambda: due, timeout=4)
    assert (due[0]["alert_id"], due[0]["label"]) == (alert.alert_id, "Tea")
    assert due[0]["device_id"] == coordinator.device_id and due[0]["address"] == ADDRESS
    assert coordinator.view(alert)["ringing"]

    await until(lambda: ended, timeout=4)
    assert (ended[0]["alert_id"], ended[0]["reason"]) == (alert.alert_id, "timeout")
    assert clock.deletes_sent() == [alert.token]
    assert coordinator.wall.state.alerts == {}


async def test_stopping_a_ringing_alert(hass, world):
    coordinator = (await add_entry(hass)).runtime_data
    due, ended = events(hass, "alert_due"), events(hass, "alert_ended")
    alert = await coordinator.wall.set_alert(
        module("core.alerts").Kind.TIMER, dt_util.now() + timedelta(seconds=1)
    )
    await until(lambda: due, timeout=4)
    assert await coordinator.async_cancel(alert.alert_id)
    await hass.async_block_till_done()
    assert ended[0]["reason"] == "cancelled"


async def test_cancelling_an_alert_that_never_rang_ends_nothing(hass, world):
    coordinator = (await add_entry(hass)).runtime_data
    ended = events(hass, "alert_ended")
    kinds = module("core.alerts").Kind
    soon = dt_util.now() + timedelta(hours=1)
    await coordinator.wall.set_alert(kinds.TIMER, soon, alert_id="a")
    await coordinator.wall.set_alert(kinds.ALARM, soon, alert_id="b")

    assert await coordinator.async_cancel_all(kinds.ALARM) == ["b"]
    assert await coordinator.async_cancel("a")
    assert not await coordinator.async_cancel("a")
    await hass.async_block_till_done()
    assert ended == []


async def test_alerts_survive_a_restart_of_the_entry(hass, world):
    entry = await add_entry(hass)
    alert = await entry.runtime_data.wall.set_alert(
        module("core.alerts").Kind.TIMER, dt_util.now() + timedelta(hours=1)
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert list(entry.runtime_data.wall.state.alerts) == [alert.alert_id]
    clock = await connect(hass, world)
    assert clock.alerts_sent()[0][0] == alert.token


async def test_alerts_whose_ring_time_ran_out_while_away_are_removed_at_start(hass, world):
    entry = await add_entry(hass)
    alerts = module("core.alerts")
    state = alerts.ClockState()
    state.alerts["old"] = alerts.Alert(
        "old", "0123456789", alerts.Kind.TIMER, dt_util.now() - timedelta(hours=2)
    )
    await hass.config_entries.async_unload(entry.entry_id)
    await module("coordinator").clock_store(hass, entry).async_save(state.as_dict())

    ended = events(hass, "alert_ended")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.wall.state.alerts == {}
    assert [(e["alert_id"], e["reason"]) for e in ended] == [("old", "expired")]
    clock = await connect(hass, world)
    assert clock.alerts_sent() == []


async def test_unload_releases_bluez(hass, world):
    entry = await add_entry(hass)
    assert world.profile
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not world.profile
    assert not world.watchers[ADDRESS] and not world.restart_watchers


async def test_removing_the_entry_removes_its_store(hass, world, tmp_path):
    entry = await add_entry(hass)
    await hass.config_entries.async_remove(entry.entry_id)
    assert not list((tmp_path / ".storage").glob("echo_wall_clock.*"))


async def test_an_adapter_that_is_gone_is_not_ready(hass, world):
    world.adapters = []
    from homeassistant.config_entries import ConfigEntryState

    entry = await add_entry(hass, loaded=False)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not world.profile


async def test_a_clock_that_stays_connected_gets_a_new_session(hass, world):
    await add_entry(hass)
    await connect(hass, world)
    world.drop_links()
    await until(lambda: len(world.links) == 2)


async def test_sessions_are_a_pause_apart(hass, world, monkeypatch):
    monkeypatch.setattr(module("coordinator"), "SESSION_PAUSE", 0.5)
    await add_entry(hass)
    await connect(hass, world)
    world.drop_links()
    await asyncio.sleep(0.3)
    assert len(world.links) == 1
    await until(lambda: len(world.links) == 2)


async def test_a_failed_link_is_tried_again_while_the_clock_is_connected(hass, world):
    world.open_failures = 1
    await add_entry(hass)
    await connect(hass, world)
    assert len(world.links) == 1


async def test_options_apply_live(hass, world):
    entry = await add_entry(hass)
    coordinator = entry.runtime_data
    due, ended = events(hass, "alert_due"), events(hass, "alert_ended")
    await coordinator.wall.set_alert(
        module("core.alerts").Kind.TIMER, dt_util.now() + timedelta(seconds=1)
    )
    await until(lambda: due, timeout=4)
    assert coordinator.ring_for == timedelta(seconds=600)

    hass.config_entries.async_update_entry(entry, options={"ring_for": 1})
    await until(lambda: ended, timeout=4)
    assert ended[0]["reason"] == "timeout"


async def test_the_adapter_is_found_by_its_address_wherever_it_sits(hass, world):
    adapter = module("bluetooth.bluez").Adapter
    world.adapters = [
        adapter("/org/bluez/hci0", "00:1A:7D:DA:71:99", "hci0", True),
        adapter("/org/bluez/hci1", ADAPTER_ADDRESS, "hci1", True),
    ]
    world.clock_adapter = "/org/bluez/hci1"
    coordinator = (await add_entry(hass)).runtime_data
    assert coordinator.adapter_path == "/org/bluez/hci1"
    await connect(hass, world)
    assert coordinator.connected
