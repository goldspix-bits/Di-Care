from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import pytest

from app.identity.access import FixedRoles
from app.network import rules
from app.network.contracts import Action, ActionKind
from app.network.rules import Tally


def test_weeks_and_months_end_with_the_running_one() -> None:
    weeks = rules.weeks(date(2027, 1, 3))
    assert len(weeks) == rules.WEEKS
    assert (weeks[-1].start, weeks[-1].complete) == (date(2026, 12, 28), False)
    assert weeks[-2].end == date(2026, 12, 27) and weeks[-2].complete
    months = rules.months(date(2027, 1, 3))
    assert [(m.start.month, m.end.day) for m in months] == [
        (8, 31), (9, 30), (10, 31), (11, 30), (12, 31), (1, 31),
    ]  # fmt: skip
    assert [m.complete for m in months] == [True] * 5 + [False]


def test_a_sum_adds_counts_and_keeps_currencies_apart() -> None:
    small = Tally(booked=10, delivered=10, scanned=5)
    small.money["INR", "expected_minor"] = 100
    big = Tally(booked=90, delivered=90, scanned=90)
    big.money["INR", "expected_minor"] = 5
    big.money["USD", "late_minor"] = 7
    big.used["power", "kWh"] = Decimal("2.5")
    total = rules.figures([small, big, Tally()])
    # A mean of 50 and 100 percent would give 75.
    assert (total.scanned, total.delivered, total.centres) == (95, 100, 2)
    assert [(m.currency, m.expected_minor, m.late_minor) for m in total.money] == [
        ("INR", 105, 0),
        ("USD", 0, 7),
    ]
    assert total.used[0].amount == Decimal("2.5")


def test_days_fall_into_their_periods() -> None:
    days = {date(2026, 11, 30): Tally(booked=1), date(2026, 12, 1): Tally(booked=2)}
    today = date(2026, 12, 25)
    assert [t.booked for t in rules.gather(days, rules.months(today))][-2:] == [1, 2]
    assert [t.booked for t in rules.gather(days, rules.weeks(today))][-4:] == [
        3,
        0,
        0,
        0,
    ]


@pytest.mark.parametrize(
    ("scanned", "delivered", "is_low"),
    [(95, 100, True), (951, 1000, False), (0, 0, False), (0, 1, True)],
)
def test_the_target_is_more_than_95_percent(
    scanned: int, delivered: int, is_low: bool
) -> None:
    assert rules.low(Tally(delivered=delivered, scanned=scanned)) is is_low


def action(kind: ActionKind, count: int = 1, days: int | None = None) -> Action:
    due = None if days is None else datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days)
    return Action.model_validate(
        dict(
            kind=kind, priority=rules.priority(kind), site_id=UUID(int=1),
            entity_id=None, count=count, due_at=due, amounts=(), owners=(),
            owner_by="role",
        )
    )  # fmt: skip


def test_safety_comes_first_and_then_the_longest_wait() -> None:
    given = [
        action("handover_late", 9, 0),
        action("invoice_late", 2),
        action("invoice_late", 50),
        action("follow_up_late", 1, 5),
        action("follow_up_late", 1, 2),
        action("loop_held", 1, 9),
    ]
    assert [(a.kind, a.count) for a in rules.in_order(given)] == [
        ("loop_held", 1),
        ("follow_up_late", 1),
        ("follow_up_late", 1),
        ("invoice_late", 50),
        ("invoice_late", 2),
        ("handover_late", 9),
    ]
    late = [a.due_at for a in rules.in_order(given) if a.kind == "follow_up_late"]
    assert late == sorted(d for d in late if d)


def test_the_head_office_can_do_nothing_else() -> None:
    allowed = {
        action
        for action in (
            "network.read", "site.read", "context.select", "session.read",
            "roster.read", "followup.read", "digest.read", "finance.review.read",
            "stock.read", "events.submit", "assist.ask", "audit.search",
        )
        if FixedRoles().permits("headoffice", action)
    }  # fmt: skip
    assert allowed == {"network.read", "site.read", "context.select"}
    assert not any(
        FixedRoles().permits(role, "network.read")
        for role in ("manager", "admin", "billing", "auditor", "capture")
    )
