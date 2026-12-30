from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest

from app.identity.access import FixedRoles
from app.reporting.digest.contracts import Digest, DigestContent, Queue, Workload
from app.reporting.digest.text import describe_digest, judge
from app.reporting.metrics.contracts import MetricRun, Watermarks
from app.reporting.summary.text import BillingFacts, build

NOW = datetime(2026, 3, 30, 1, tzinfo=UTC)
ID = UUID(int=9)


@pytest.mark.parametrize(
    ("age", "stale"),
    [
        (timedelta(0), False),
        (timedelta(hours=48), False),
        (timedelta(hours=48, seconds=1), True),
        (None, True),
    ],
)
def test_a_quiet_source_is_stale_after_two_days(
    age: timedelta | None, stale: bool
) -> None:
    last = None if age is None else NOW - age
    (source,) = judge([("uses", last)], NOW)
    assert (source.last_recorded_at, source.stale) == (last, stale)


def digest(revision: int, reason: str | None, stale: bool) -> Digest:
    fresh = NOW - timedelta(hours=1)
    run = MetricRun(
        run_id=ID, week_start=date(2026, 3, 23), week_end=date(2026, 3, 29),
        definition_version=1, cutoff=NOW, week_complete=True, unresolved_sessions=0,
        sources=Watermarks(roster=fresh, sessions=fresh, uses=fresh), values=(),
    )  # fmt: skip
    queue = Queue(
        as_of=NOW, missing_readings=(), held_loops=(ID,),
        handover_tasks=Workload(open=3, past_due=1),
        follow_ups=Workload(open=2, past_due=0), unassigned_sessions=4,
        stock_decisions=5, expense_decisions=6,
    )  # fmt: skip
    sources = judge([("roster", fresh), ("billing", None if stale else fresh)], NOW)
    content = DigestContent(
        summary=build("SITE-1", "Asia/Kolkata", run, (), BillingFacts((), frozenset())),
        queue=queue, sources=sources, freshness="stale" if stale else "fresh",
    )  # fmt: skip
    return Digest(
        digest_id=ID, week_start=run.week_start, revision=revision, reason=reason,
        created_at=NOW, freshness=content.freshness, superseded=False,
        content_hash="ab" * 32, content=content,
    )  # fmt: skip


def test_the_document_says_what_waits_and_what_is_out_of_date() -> None:
    words = [line.text for line in describe_digest(digest(2, "late_bill", True))]
    assert words[:4] == [
        "Monday digest SITE-1",
        "Revision 2, late bill",
        "Made: 30 March 2026, 06:30 (Asia/Kolkata)",
        "Out of date: billing",
    ]
    for expected in (
        "Machine loops on hold: 1",
        "Handover tasks: 3 open, 1 past due",
        "Follow-ups: 2 open, 0 past due",
        "Lost sessions without a follow-up: 4",
        "Stock corrections waiting for a decision: 5",
        "Expenses waiting for a decision: 6",
        "Billing comparisons: nothing recorded",
        "Centre summary SITE-1",
    ):
        assert expected in words, expected


def test_a_fresh_digest_has_no_warning() -> None:
    words = [line.text for line in describe_digest(digest(1, None, False))]
    assert words[1] == "Revision 1"
    assert not any(word.startswith("Out of date") for word in words)


def test_only_managers_have_an_inbox() -> None:
    roles = FixedRoles()
    for role in ("capture", "billing", "release", "manager", "checker", "approver"):
        for action in ("digest.read", "digest.make"):
            assert roles.permits(role, action) == (role == "manager")
