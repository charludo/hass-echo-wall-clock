import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from world import add_entry, connect, events, until

DOMAIN = "echo_wall_clock"
SECOND = "F8:54:B8:00:00:02"


async def call(hass, service, **data):
    return await hass.services.async_call(
        DOMAIN, service, data, blocking=True, return_response=True
    )


async def raises(hass, key, service, **data):
    with pytest.raises(ServiceValidationError) as error:
        await call(hass, service, **data)
    assert error.value.translation_key == key


async def test_timer_lifecycle(hass, world):
    await add_entry(hass)
    clock = await connect(hass, world)

    started = await call(hass, "set_timer", duration={"minutes": 5}, label="Pasta")
    alert_id = started["alert_id"]
    assert started["kind"] == "timer" and started["label"] == "Pasta" and not started["ringing"]
    assert clock.alerts_sent()[-1][:2] == (started["token"], "TIMER")

    state = hass.states.get("sensor.echowallclk0be_next_timer")
    assert state.attributes["alerts"][0]["alert_id"] == alert_id

    longer = await call(hass, "update_alert", alert_id=alert_id, extend={"minutes": 2})
    assert longer["at"] > started["at"] and longer["token"] == started["token"]
    assert clock.alerts_sent()[-1][0] == started["token"]

    listed = await call(hass, "list_alerts")
    assert listed["connected"] and [a["alert_id"] for a in listed["alerts"]] == [alert_id]

    cancelled = await call(hass, "cancel_alert", alert_id=alert_id)
    assert cancelled["cancelled"] and cancelled["alert_id"] == alert_id
    assert clock.deletes_sent() == [started["token"]]
    await hass.async_block_till_done()
    assert hass.states.get("sensor.echowallclk0be_next_timer").state == "unknown"

    await raises(hass, "unknown_alert", "cancel_alert", alert_id=alert_id)


async def test_alarm_at_a_time_of_day_and_cancel_all(hass, world):
    await add_entry(hass)
    clock = await connect(hass, world)
    alarm = await call(hass, "set_alarm", at="06:30", alert_id="wake")
    at = dt_util.parse_datetime(alarm["at"])
    assert (at.hour, at.minute) == (6, 30) and at > dt_util.now()
    await call(hass, "set_reminder", at=(dt_util.now() + dt_util.dt.timedelta(hours=2)).isoformat())
    assert {a[1] for a in clock.alerts_sent()} == {"ALARM", "REMINDER"}

    # A caller's id never reaches the clock: it gets a numeric token.
    assert alarm["alert_id"] == "wake"
    assert alarm["token"].isdigit() and len(alarm["token"]) == 10
    assert all(a[0].isdigit() for a in clock.alerts_sent())

    done = await call(hass, "cancel_all", kind="alarm")
    assert done["cancelled"] == ["wake"]
    assert clock.deletes_sent() == [alarm["token"]]
    assert len((await call(hass, "list_alerts"))["alerts"]) == 1
    assert [a["kind"] for a in (await call(hass, "list_alerts", kind="alarm"))["alerts"]] == []

    assert len((await call(hass, "cancel_all"))["cancelled"]) == 1


async def test_setting_an_existing_id_replaces_it_and_keeps_its_token(hass, world):
    await add_entry(hass)
    clock = await connect(hass, world)
    first = await call(hass, "set_timer", duration=600, alert_id="x", label="Keep")
    second = await call(hass, "set_alarm", at="23:59", alert_id="x")
    assert (second["token"], second["kind"], second["label"]) == (first["token"], "alarm", "Keep")
    assert clock.deletes_sent() == [first["token"]]
    assert len((await call(hass, "list_alerts"))["alerts"]) == 1


async def test_rejects_the_past_and_missing_changes(hass, world):
    await add_entry(hass)
    await raises(hass, "in_the_past", "set_reminder", at="2020-01-01 10:00:00")
    await call(hass, "set_timer", duration=600, alert_id="t")
    await raises(hass, "no_change", "update_alert", alert_id="t")
    await raises(hass, "unknown_alert", "update_alert", alert_id="nope", duration=60)


async def test_moving_an_alert_into_the_past_cancels_it(hass, world):
    await add_entry(hass)
    clock = await connect(hass, world)
    timer = await call(hass, "set_timer", duration=600, alert_id="t")
    result = await call(hass, "update_alert", alert_id="t", extend="-00:20:00")
    assert result["cancelled"] and result["alert_id"] == "t"
    assert clock.deletes_sent() == [timer["token"]]
    assert (await call(hass, "list_alerts"))["alerts"] == []


async def test_changes_while_away_reach_the_clock_later(hass, world):
    await add_entry(hass)
    kept = await call(hass, "set_timer", duration=600)
    gone = await call(hass, "set_timer", duration=900)
    await call(hass, "cancel_alert", alert_id=gone["alert_id"])
    assert not (await call(hass, "list_alerts"))["connected"]

    clock = await connect(hass, world)
    assert [a[0] for a in clock.alerts_sent()] == [kept["token"]]
    assert clock.deletes_sent() == [gone["token"]]


async def test_a_due_alert_rings_and_stopping_it_ends_it(hass, world):
    await add_entry(hass)
    await connect(hass, world)
    due, ended = events(hass, "alert_due"), events(hass, "alert_ended")
    timer = await call(hass, "set_timer", duration=1)
    await until(lambda: due, timeout=4)
    assert (await call(hass, "list_alerts"))["alerts"][0]["ringing"]

    await call(hass, "cancel_alert", alert_id=timer["alert_id"])
    await until(lambda: ended)
    assert ended[0]["reason"] == "cancelled"


async def test_sync_time(hass, world):
    await add_entry(hass)
    clock = await connect(hass, world)
    before = len(clock.time_infos())
    assert await hass.services.async_call(DOMAIN, "sync_time", {}, blocking=True) is None
    assert len(clock.time_infos()) == before + 1


async def test_no_clock_loaded(hass, world):
    entry = await add_entry(hass)
    await hass.config_entries.async_unload(entry.entry_id)
    await raises(hass, "no_clock", "list_alerts")


async def test_several_clocks_need_a_device_id(hass, world):
    first = await add_entry(hass)
    second = await add_entry(hass, address=SECOND, title="EchoWallClk0BF")
    await raises(hass, "which_clock", "list_alerts")

    device = dr.async_get(hass).async_get(second.runtime_data.device_id)
    await call(hass, "set_timer", duration=600, device_id=device.id, alert_id="there")
    assert list(second.runtime_data.wall.state.alerts) == ["there"]
    assert first.runtime_data.wall.state.alerts == {}

    await raises(hass, "unknown_clock", "list_alerts", device_id="nonsense")
