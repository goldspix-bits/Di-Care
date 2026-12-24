from datetime import UTC, datetime, timedelta
from typing import Any

from app.hardware.service import ACTIONS, late
from app.identity.access import FixedRoles

AT = datetime(2026, 12, 27, 8, tzinfo=UTC)  # A Sunday counts like any other day.


def case(now: timedelta, **done: timedelta) -> dict[str, Any]:
    times = {name: AT + after for name, after in done.items()}
    return (
        dict(reported_at=AT, checked_at=AT + now, acknowledged_at=None, closed_at=None)
        | times
    )


def test_the_targets_count_from_the_report() -> None:
    minute, hour = timedelta(minutes=1), timedelta(hours=1)
    assert late(case(30 * minute)) is None
    assert late(case(31 * minute)) == "acknowledge"
    assert late(case(9 * hour, acknowledged_at=5 * minute)) is None
    assert late(case(25 * hour, acknowledged_at=5 * minute)) == "replace"
    done = dict(acknowledged_at=5 * minute, closed_at=20 * hour)
    assert late(case(99 * hour, **done)) is None


def test_who_does_what() -> None:
    roles = FixedRoles()
    may = {
        role: {step for step, action in ACTIONS.items() if roles.permits(role, action)}
        for role in ("capture", "technician", "manager", "warehouse", "billing")
    }
    assert may["capture"] == may["technician"] == {"report", "close"}
    assert may["manager"] == {"add", "settle", "report", "close"}
    assert may["warehouse"] == {"add", "settle", "acknowledge", "send"}
    assert may["billing"] == set()
