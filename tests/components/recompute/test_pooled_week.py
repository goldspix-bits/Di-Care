from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from app.reporting.digest.contracts import CentreWeek, Freshness, Queue, Workload
from app.reporting.digest.rollup import pool
from app.reporting.metrics.contracts import MetricValue
from app.reporting.metrics.rules import METRICS

WEEK = date(2026, 3, 23)


def centre(
    n: int,
    counts: tuple[int, int] | None,
    *,
    freshness: Freshness = "fresh",
    definition: int = 1,
    waiting: int = 1,
) -> CentreWeek:
    known = counts or (None, None)
    values = tuple(
        MetricValue(
            metric=metric, numerator=known[0], denominator=known[1],
            unknown_reason=None if counts else "no_roster",
        )
        for metric in METRICS
    )  # fmt: skip
    queue = Queue(
        as_of=datetime(2026, 3, 30, tzinfo=UTC), missing_readings=(),
        held_loops=(UUID(int=1),) * waiting,
        handover_tasks=Workload(open=waiting, past_due=1),
        follow_ups=Workload(open=2, past_due=0), unassigned_sessions=waiting,
        stock_decisions=3, expense_decisions=4,
    )  # fmt: skip
    return CentreWeek(
        site_id=UUID(int=n), entity_id=None, site_code=f"SITE-{n}",
        digest_id=UUID(int=100 + n), revision=1, freshness=freshness,
        definition_version=definition, values=values, queue=queue,
    )  # fmt: skip


def missing(n: int) -> CentreWeek:
    return CentreWeek(
        site_id=UUID(int=n), entity_id=None, site_code=f"SITE-{n}", digest_id=None,
        revision=None, freshness=None, definition_version=None, values=(), queue=None,
    )  # fmt: skip


def coverage(*centres: CentreWeek) -> tuple[int | None, int | None, int, int]:
    value = pool(WEEK, centres).values[0]
    return value.numerator, value.denominator, value.centres, value.left_out


def test_a_large_centre_weighs_more_than_a_small_one() -> None:
    # The mean of 100% and 50% is 75%. The pooled rate is 102 of 202.
    assert coverage(centre(1, (2, 2)), centre(2, (100, 200))) == (102, 202, 2, 0)


@pytest.mark.parametrize(
    "other", [missing(2), centre(2, None), centre(2, (5, 5), definition=0)]
)
def test_a_centre_without_a_comparable_figure_is_left_out(other: CentreWeek) -> None:
    found = pool(WEEK, (centre(1, (1, 2)), other))
    assert coverage(centre(1, (1, 2)), other) == (1, 2, 1, 1)
    assert not found.complete and [c.site_code for c in found.centres] == [
        "SITE-1",
        "SITE-2",
    ]


def test_a_week_without_deliveries_is_a_known_zero() -> None:
    assert coverage(centre(1, (0, 0)), centre(2, (1, 2))) == (1, 2, 2, 0)


def test_nothing_known_is_unknown_and_not_zero() -> None:
    assert coverage(missing(1), centre(2, None)) == (None, None, 0, 2)
    found = pool(WEEK, (missing(1),))
    assert (found.waiting, found.freshness, found.complete) == (None, None, False)


def test_what_waits_is_added_and_one_stale_centre_shows() -> None:
    found = pool(WEEK, (centre(1, (1, 1)), centre(2, (1, 1), waiting=4)))
    assert found.complete and found.freshness == "fresh"
    waiting = found.waiting
    assert waiting is not None
    assert waiting.model_dump() == {
        "missing_readings": 0,
        "held_loops": 5,
        "handover_tasks": {"open": 5, "past_due": 2},
        "follow_ups": {"open": 4, "past_due": 0},
        "unassigned_sessions": 5,
        "stock_decisions": 6,
        "expense_decisions": 8,
    }
    stale = pool(WEEK, (centre(1, (1, 1)), centre(2, (1, 1), freshness="stale")))
    assert stale.freshness == "stale" and stale.complete
