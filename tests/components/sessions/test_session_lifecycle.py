from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.sessions.lifecycle import Refused, State, require_time, require_transition

ALLOWED = {
    ("draft", "started"),
    ("draft", "cancelled"),
    ("draft", "missed"),
    ("started", "completed"),
    ("started", "shortened"),
}
NOW = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
STARTED = datetime(2026, 1, 5, 6, 30, tzinfo=UTC)


@pytest.mark.parametrize("current", list(State))
@pytest.mark.parametrize("target", list(State))
def test_transition_table(current: State, target: State) -> None:
    if (current.value, target.value) in ALLOWED:
        require_transition(current, target, 3, 3)
        return
    with pytest.raises(Refused) as refusal:
        require_transition(current, target, 3, 3)
    ended = current.value in ("completed", "shortened", "cancelled", "missed")
    assert refusal.value.status == 409
    assert refusal.value.code == (
        "session_ended" if ended else "transition_not_allowed"
    )


@pytest.mark.parametrize("expected", [2, 4])
def test_other_versions_are_stale(expected: int) -> None:
    with pytest.raises(Refused) as refusal:
        require_transition(State.DRAFT, State.STARTED, 3, expected)
    assert (refusal.value.status, refusal.value.code, refusal.value.retry) == (
        409,
        "stale_version",
        "after_refresh",
    )


def test_end_must_not_precede_start() -> None:
    require_time(STARTED, NOW, STARTED)
    with pytest.raises(Refused, match="reversed_times"):
        require_time(STARTED - timedelta(microseconds=1), NOW, STARTED)
    # 11:59 at +05:30 is 06:29 UTC, one minute before the start.
    ist = timezone(timedelta(hours=5, minutes=30))
    with pytest.raises(Refused, match="reversed_times"):
        require_time(datetime(2026, 1, 5, 11, 59, tzinfo=ist), NOW, STARTED)


def test_future_times_allow_only_small_clock_drift() -> None:
    require_time(NOW + timedelta(minutes=5), NOW, None)
    with pytest.raises(Refused, match="time_in_future"):
        require_time(NOW + timedelta(minutes=5, microseconds=1), NOW, None)
