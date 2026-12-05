"""Sessions with a stand-in clock: what it's told, and when."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fakeclock import FakeClock

from echo_wall_clock.core.alerts import ClockState, Kind
from echo_wall_clock.core.session import WallClock

CET = timezone(timedelta(hours=1))
NOW = datetime(2026, 10, 31, 16, 0, tzinfo=CET)


def make_wall(state=None, **options):
    return WallClock(state or ClockState(), lambda: NOW, settle=0, discover_timeout=0.2, **options)


async def until(check, timeout=2.0):
    end = asyncio.get_running_loop().time() + timeout
    while not check():
        assert asyncio.get_running_loop().time() < end, "timed out"
        await asyncio.sleep(0.01)


async def start(wall: WallClock, fake: FakeClock):
    link = fake.link()

    async def opener():
        return link

    task = asyncio.create_task(wall.run_session(opener))
    await until(lambda: "Notifications/ClearIndicator" in fake.names() or task.done())
    return link, task


async def test_session_brings_the_clock_up_to_date():
    wall = make_wall()
    alert = await wall.set_alert(Kind.TIMER, NOW + timedelta(minutes=5), alert_id="t1")
    fake = FakeClock()
    link, task = await start(wall, fake)

    assert wall.connected
    assert fake.names() == [
        "Alexa.Discovery/Discover",
        "Alexa.Gadget.StateListener/StateUpdate",
        "Alerts/SetAlert",
        "Notifications/ClearIndicator",
    ]
    assert fake.time_infos() == ["2026-10-31T16:00:00+01:00"]
    assert fake.alerts_sent() == [(alert.token, "TIMER", "2026-10-31T16:05:00+01:00")]
    assert wall.state.info.firmware == "102"

    link.drop()
    await asyncio.wait_for(task, 1)
    assert not wall.connected


async def test_changes_while_connected_go_out_at_once():
    wall = make_wall()
    fake = FakeClock()
    link, task = await start(wall, fake)

    alert = await wall.set_alert(Kind.ALARM, NOW + timedelta(hours=8))
    assert fake.alerts_sent()[-1] == (alert.token, "ALARM", "2026-11-01T00:00:00+01:00")
    assert alert.token.isdigit() and len(alert.token) == 10

    assert alert.alert_id == alert.token
    await wall.move_alert(alert.alert_id, NOW + timedelta(hours=9))
    assert fake.alerts_sent()[-1][2] == "2026-11-01T01:00:00+01:00"

    await wall.set_alert(Kind.REMINDER, NOW + timedelta(hours=9), alert_id=alert.alert_id)
    assert fake.deletes_sent() == [alert.token]

    assert await wall.cancel_alert(alert.alert_id)
    assert fake.deletes_sent() == [alert.token, alert.token]
    assert not await wall.cancel_alert("nope")

    await wall.set_indicator(True)
    assert fake.names()[-1] == "Notifications/SetIndicator"

    link.drop()
    await task


async def test_the_clock_only_gets_numeric_tokens_of_its_own():
    """The clock reads tokens as numbers: callers' ids (like "first")
    would all collide. Each alert gets its own 10-digit token instead."""
    wall = make_wall()
    fake = FakeClock()
    link, task = await start(wall, fake)
    long = await wall.set_alert(Kind.TIMER, NOW + timedelta(minutes=40), alert_id="first")
    short = await wall.set_alert(Kind.TIMER, NOW + timedelta(minutes=1), alert_id="second")
    await wall.set_alert(Kind.REMINDER, NOW + timedelta(hours=1), alert_id="third")
    assert long.token != short.token
    tokens = [a[0] for a in fake.alerts_sent()]
    assert len(set(tokens)) == 3
    assert all(t.isdigit() and len(t) == 10 for t in tokens)

    fake.received.clear()
    await wall.move_alert("first", NOW + timedelta(minutes=45))
    await wall.cancel_alert("second")
    assert fake.alerts_sent() == [(long.token, "TIMER", "2026-10-31T16:45:00+01:00")]
    assert fake.deletes_sent() == [short.token]
    assert list(wall.state.alerts) == ["first", "third"]
    link.drop()
    await task


async def test_cancelled_while_away_is_deleted_next_time():
    wall = make_wall()
    gone = await wall.set_alert(Kind.TIMER, NOW + timedelta(minutes=5), alert_id="gone")
    kept = await wall.set_alert(Kind.TIMER, NOW + timedelta(minutes=9), alert_id="kept")
    assert await wall.cancel_alert("gone")
    assert wall.state.pending_deletes == {gone.token}

    fake = FakeClock()
    link, task = await start(wall, fake)
    assert fake.deletes_sent() == [gone.token]
    assert [a[0] for a in fake.alerts_sent()] == [kept.token]
    assert wall.state.pending_deletes == set()
    link.drop()
    await task


async def test_time_is_resent_while_connected():
    wall = make_wall(time_sync_every=timedelta(seconds=0.05))
    fake = FakeClock()
    link, task = await start(wall, fake)
    await until(lambda: len(fake.time_infos()) >= 3)
    link.drop()
    await task


async def test_carries_on_without_a_discover_response():
    wall = make_wall()
    fake = FakeClock(answer_discover=False)
    link, task = await start(wall, fake)
    assert "Alexa.Gadget.StateListener/StateUpdate" in fake.names()
    assert wall.state.info is None
    link.drop()
    await task


async def test_nothing_is_sent_while_away():
    wall = make_wall()
    assert not await wall.sync_time()
    alert = await wall.set_alert(Kind.TIMER, NOW + timedelta(minutes=1))
    assert alert.alert_id in wall.state.alerts


async def test_expiring_alerts_is_reported():
    changes = []
    wall = make_wall(on_change=lambda: changes.append(1))
    await wall.set_alert(Kind.TIMER, NOW - timedelta(minutes=30), alert_id="old", label="Pasta")
    await wall.set_alert(Kind.ALARM, NOW + timedelta(hours=1), alert_id="new")
    await wall.cancel_alert("ghost")

    gone = wall.expire(timedelta(minutes=10))
    assert [a.alert_id for a in gone] == ["old"]
    assert list(wall.state.alerts) == ["new"]
    assert changes


async def test_rejects_bad_alerts():
    wall = make_wall()
    with pytest.raises(ValueError):
        await wall.set_alert("snooze", NOW)
    with pytest.raises(ValueError):
        await wall.set_alert(Kind.TIMER, datetime(2026, 1, 1))
    with pytest.raises(KeyError):
        await wall.move_alert("nope", NOW)
