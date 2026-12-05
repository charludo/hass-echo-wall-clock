"""Timers from elsewhere appearing on the clock."""

from datetime import timedelta

from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from test_services import call
from world import add_entry, until

PASTA = "timer:timer.pasta"


async def timers(hass) -> None:
    assert await async_setup_component(
        hass,
        "timer",
        {"timer": {"pasta": {"duration": "00:05:00"}, "tea": {"duration": "00:00:01"}}},
    )


async def timer_action(hass, action: str, entity_id: str = "timer.pasta") -> None:
    await hass.services.async_call("timer", action, {"entity_id": entity_id}, blocking=True)
    await hass.async_block_till_done()


def alerts(entry) -> dict:
    return entry.runtime_data.wall.state.alerts


def close_to(at, expected) -> bool:
    return abs(at - expected) < timedelta(seconds=3)


async def test_timer_helpers_appear_on_the_clock(hass, world):
    await timers(hass)
    entry = await add_entry(hass)

    await timer_action(hass, "start")
    alert = alerts(entry)[PASTA]
    assert (alert.kind, alert.label) == ("timer", "pasta")
    assert close_to(alert.at, dt_util.now() + timedelta(minutes=5))

    await timer_action(hass, "pause")
    assert PASTA not in alerts(entry)
    await timer_action(hass, "start")
    assert PASTA in alerts(entry)
    await timer_action(hass, "cancel")
    assert PASTA not in alerts(entry)


async def test_a_finished_timer_keeps_ringing(hass, world):
    await timers(hass)
    entry = await add_entry(hass)
    await timer_action(hass, "start", "timer.tea")
    assert "timer:timer.tea" in alerts(entry)
    await until(lambda: hass.states.get("timer.tea").state == "idle")
    await hass.async_block_till_done()
    assert "timer:timer.tea" in alerts(entry)


async def test_running_timers_are_picked_up_at_start(hass, world):
    await timers(hass)
    await timer_action(hass, "start")
    entry = await add_entry(hass)
    assert PASTA in alerts(entry)


async def test_mirroring_can_be_turned_off(hass, world):
    await timers(hass)
    entry = await add_entry(hass, {"mirror_timers": False, "mirror_voice_timers": False})

    await timer_action(hass, "start")
    assert alerts(entry) == {}


async def test_stale_mirrored_alerts_go_and_others_stay(hass, world):
    entry = await add_entry(hass)
    await call(hass, "set_timer", duration={"minutes": 5}, alert_id="mine")
    await entry.runtime_data.wall.set_alert(
        "timer", dt_util.now() + timedelta(minutes=5), "timer:timer.lost-in-a-restart"
    )

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert list(alerts(entry)) == ["mine"]


async def test_options_switch_mirroring_live(hass, world):
    await timers(hass)
    entry = await add_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"ring_for": 600, "mirror_timers": False, "mirror_voice_timers": True}
    )
    await hass.async_block_till_done()
    assert entry.options["mirror_timers"] is False

    await timer_action(hass, "start")
    assert PASTA not in alerts(entry)
