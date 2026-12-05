from datetime import datetime, timedelta, timezone

import pytest
from fakeclock import discover_response

from echo_wall_clock.core import protocol
from echo_wall_clock.core.alerts import TOKEN_DIGITS, Alert, ClockState, Kind

CET = timezone(timedelta(hours=1))


def test_state_round_trips():
    state = ClockState(
        alerts={
            "pasta": Alert(
                "pasta", "0123456789", Kind.TIMER, datetime(2026, 10, 31, tzinfo=CET), "Pasta"
            ),
            "wake": Alert("wake", "9876543210", Kind.ALARM, datetime(2026, 11, 1, 7, tzinfo=CET)),
        },
        pending_deletes={"1111111111", "2222222222"},
        indicator=True,
        info=protocol.parse_discover_response(discover_response()),
    )
    assert ClockState.from_dict(state.as_dict()) == state
    assert ClockState.from_dict(ClockState().as_dict()) == ClockState()


def test_state_is_read_exactly():
    data = ClockState().as_dict()
    with pytest.raises(KeyError):
        ClockState.from_dict({k: v for k, v in data.items() if k != "indicator"})
    with pytest.raises(ValueError):
        Alert.from_dict(
            {
                **Alert("a", "1", Kind.TIMER, datetime(2026, 1, 1, tzinfo=CET)).as_dict(),
                "kind": "snooze",
            }
        )


def test_tokens_avoid_live_alerts_and_pending_deletes(monkeypatch):
    state = ClockState(
        alerts={"a": Alert("a", "0000000001", Kind.TIMER, datetime(2026, 1, 1, tzinfo=CET))},
        pending_deletes={"0000000002"},
    )
    draws = iter([1, 2, 3])
    monkeypatch.setattr("secrets.randbelow", lambda _: next(draws))
    assert state.new_token() == "0000000003"


def test_tokens_have_ten_digits():
    token = ClockState().new_token()
    assert token.isdigit() and len(token) == TOKEN_DIGITS
