"""How care, people and safety are counted, without a database."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.network.care import Tally, count_follow_up, figures, gather
from app.network.causes import cause
from app.network.contracts import Period


@pytest.mark.parametrize(
    ("typed", "sorted_as"),
    [
        ("no_transport", "travel"),
        ("low_blood_pressure", "low_pressure"),
        ("access_problem", "access"),
        ("fistula_clotted", "clotted"),
        ("machine_alarm", "machine"),
        ("did_not_come", "did_not_come"),
        ("admitted_with_fever", "hospital"),
        # Parts of words do not count, and a name never leaves the centre.
        ("nurserymen", "other"),
        ("mrs_rao_will_call", "other"),
        (None, "other"),
    ],
)
def test_a_typed_reason_becomes_one_fixed_cause(
    typed: str | None, sorted_as: str
) -> None:
    assert cause(typed) == sorted_as


def test_a_person_counts_once_in_a_period_and_once_at_each_centre() -> None:
    monday = date(2026, 12, 14)
    person = object()
    days = {
        monday + timedelta(days=n): Tally(booked=1, missed=1, people={person})
        for n in (0, 2, 4, 7)
    }
    week = Period(start=monday, end=monday + timedelta(days=6), complete=True)
    (one,) = gather(days, [week])
    # The references are gone once the persons of the period are counted.
    assert (one.booked, one.missed, one.patients, one.people) == (3, 3, 1, set())
    (other,) = gather({monday: Tally(booked=1, people={person})}, [week])
    total = figures([one, other, Tally()])
    assert (total.centres, total.booked, total.patients) == (2, 4, 2)


def test_a_follow_up_closed_before_the_loss_does_not_settle_it() -> None:
    early = Tally()
    count_follow_up(early, "done", False, True)
    assert (early.followed, early.closed, early.closed_in_time) == (0, 0, 0)
    settled = Tally()
    count_follow_up(settled, "done", True, True)
    assert (settled.followed, settled.closed, settled.closed_in_time) == (1, 1, 1)
    still_open = Tally()
    count_follow_up(still_open, "open", False, False)
    assert (still_open.followed, still_open.closed, still_open.closed_in_time) == (
        1, 0, 0,
    )  # fmt: skip


def test_sums_keep_hours_and_put_the_most_frequent_cause_first() -> None:
    one = Tally(booked=1, repair_hours=Decimal("1.25"), minutes=Decimal("240.4"))
    one.causes.update({("missed", "unwell"): 1, ("missed", "travel"): 2})
    two = Tally(booked=1, repair_hours=Decimal("2.5"))
    two.causes.update({("shortened", "asked"): 5})
    total = figures([one, two])
    assert (total.repair_hours, total.minutes) == (Decimal("3.8"), 240)
    assert [(c.state, c.cause, c.count) for c in total.causes] == [
        ("shortened", "asked", 5),
        ("missed", "travel", 2),
        ("missed", "unwell", 1),
    ]
