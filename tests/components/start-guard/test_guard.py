from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from app.centre.guard.service import LoopState, Start, StartDenied

NOW = datetime(2026, 1, 1, tzinfo=UTC)
PAST = NOW - timedelta(seconds=1)
FUTURE = NOW + timedelta(seconds=1)
REQUEST = Start(UUID(int=1), UUID(int=2), 7)
CURRENT = LoopState(
    version=7,
    status="released",
    policy_id=UUID(int=3),
    released_at=PAST,
    release_until=FUTURE,
    confirmed_version=7,
    confirmed_at=NOW,
    confirmed_until=FUTURE,
)


def test_current_explicit_release_with_matching_writer_confirmation() -> None:
    CURRENT.require_current(REQUEST, NOW)


@pytest.mark.parametrize(
    "state",
    [
        replace(CURRENT, status="held"),
        replace(CURRENT, status="unknown"),
        replace(CURRENT, policy_id=None),
        replace(CURRENT, released_at=None),
        replace(CURRENT, released_at=FUTURE),
        replace(CURRENT, release_until=NOW),
        replace(CURRENT, release_until=None),
        replace(CURRENT, version=8, confirmed_version=8),
        replace(CURRENT, confirmed_version=6),
        replace(CURRENT, confirmed_version=None),
        replace(CURRENT, confirmed_at=None),
        replace(CURRENT, confirmed_at=FUTURE),
        replace(CURRENT, confirmed_at=PAST - timedelta(seconds=1)),
        replace(CURRENT, confirmed_until=NOW),
        replace(CURRENT, confirmed_until=None),
    ],
)
def test_denies_unverified_or_stale_release(state: LoopState) -> None:
    with pytest.raises(StartDenied):
        state.require_current(REQUEST, NOW)


@pytest.mark.parametrize("version", [True, 0, -1, 2**63])
def test_refuses_bad_revision(version: int) -> None:
    with pytest.raises(StartDenied):
        replace(REQUEST, version=version)


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (CURRENT, "released"),
        (replace(CURRENT, status="held"), "held"),
        (replace(CURRENT, status="held", policy_id=None), "held"),
        (replace(CURRENT, status="unknown"), "unknown"),
        (replace(CURRENT, confirmed_at=None), "unknown"),
        (replace(CURRENT, confirmed_version=6), "stale"),
        (replace(CURRENT, release_until=NOW), "stale"),
    ],
)
def test_readiness_separates_held_stale_and_unknown(
    state: LoopState, expected: str
) -> None:
    assert state.readiness(NOW) == expected
    if expected != "released":
        with pytest.raises(StartDenied) as denial:
            state.require_current(REQUEST, NOW)
        assert denial.value.readiness == expected
