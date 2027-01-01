"""When a day is short of stock, and how late an invoice is, without a database."""

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace as Row
from typing import Any

import pytest

from app.network.money import figures, late, waited
from app.network.supply import essential, expiring_soon, short_on

MONDAY = date(2026, 12, 14)


def day(n: int) -> date:
    return MONDAY + timedelta(days=n)


def move(n: int, moved: int, expiry: int | None = 99) -> Any:
    return Row(
        day=day(n), moved=Decimal(moved), expiry=None if expiry is None else day(expiry)
    )


def test_the_stock_of_the_morning_has_to_cover_the_bookings() -> None:
    moves = [move(0, 10), move(1, -6), move(2, 20), move(2, -5)]
    needs = {day(n): 5 for n in range(4)}
    # Nothing is known before the first delivery. That of the third day came too late.
    assert short_on(moves, needs, Decimal(1)) == {
        day(1): False,
        day(2): True,
        day(3): False,
    }
    # Exactly enough is enough.
    assert short_on(moves, {day(1): 5}, Decimal(2)) == {day(1): False}


def test_expired_stock_does_not_count_and_a_day_without_a_booking_says_nothing() -> (
    None
):
    moves = [move(0, 10, expiry=2)]
    needs = {day(1): 0, day(2): 5, day(3): 5}
    assert short_on(moves, needs, Decimal(1)) == {day(2): False, day(3): True}
    assert short_on([move(0, 10, expiry=None)], {day(3): 5}, Decimal(1)) == {
        day(3): False
    }
    assert short_on([], needs, Decimal(1)) == {}


@pytest.mark.parametrize(
    ("change", "listed", "unsure"),
    [
        ({}, 1, 0),
        ({"expiry": day(91)}, 0, 0),
        ({"on_hand": "0", "status": "usable"}, 0, 0),
        # A count found some, and the difference is not settled.
        ({"on_hand": "0", "status": "unknown"}, 0, 1),
        ({"on_hand": "4", "status": "unknown"}, 0, 1),
        ({"on_hand": None, "status": "unknown"}, 0, 1),
        ({"on_hand": "-2", "status": "unknown"}, 0, 1),
        ({"on_hand": "0", "status": "unknown", "expiry": day(91)}, 0, 0),
        # Without a date, it can expire at any time.
        ({"on_hand": "4", "status": "unknown", "expiry": None}, 0, 1),
        ({"on_hand": "4", "status": "held", "expiry": None}, 0, 1),
        # A lot that expired or is on hold says so, and no more that it is unknown.
        ({"on_hand": "-2", "status": "expired", "expiry": day(-1)}, 0, 1),
        ({"on_hand": "0", "status": "expired", "expiry": day(-1)}, 0, 0),
        ({"on_hand": "0", "status": "held", "lot_id": "open"}, 0, 1),
        ({"on_hand": "0", "status": "expired", "lot_id": "open"}, 0, 1),
        # Its amount on record is no amount to add up.
        ({"on_hand": "4", "lot_id": "open"}, 0, 1),
    ],
)
def test_stock_that_nobody_is_sure_of_is_not_called_absent(
    change: dict[str, Any], listed: int, unsure: int
) -> None:
    lot = dict(
        lot_id="lot", lot_code="L", expiry=day(90), status="usable", on_hand="4"
    )  # fmt: skip
    item = Row(item_id="i", code="TUBE", base_unit="each", lots=[Row(**lot | change)])
    found, open_ones = expiring_soon([item], {}, {"open"}, MONDAY)
    assert (len(found), len(open_ones)) == (listed, unsure)


def test_stock_on_hold_is_not_stock_that_can_move() -> None:
    def item(lot_id: str, code: str, **change: Any) -> Any:
        lot = dict(
            lot_id=lot_id, lot_code=code, expiry=day(30), status="held", on_hand="4"
        )
        return Row(
            item_id="i", code="TUBE", base_unit="each", lots=[Row(**(lot | change))]
        )

    # An expired lot is reported as expired, so the hold has to be named apart.
    found, open_ones = expiring_soon(
        [
            item("lot", "L"),
            item("gone", "G", expiry=day(-1), status="expired"),
            item("free", "F", status="usable", expiry=day(10)),
        ],
        {"i": Row(cost=100, currency="INR")},
        set(),
        MONDAY,
        {"lot", "gone"},
    )
    assert open_ones == []
    assert [(one.lot_code, one.on_hold, one.value_minor) for one in found] == [
        ("G", True, 400),
        ("F", False, 400),
        ("L", True, 400),
    ]
    assert [one for one in found if not one.on_hold] == [found[1]]


def test_essential_is_what_every_kit_contains() -> None:
    def kit(**lines: str) -> Any:
        return Row(
            components=[Row(item_id=item, quantity=qty) for item, qty in lines.items()]
        )

    assert essential([kit(tube="2", salt="1"), kit(tube="1", extra="1")]) == {
        "tube": Decimal(1)
    }
    assert essential([]) == {}


@pytest.mark.parametrize(
    ("days", "group"),
    [(1, "to_7"), (7, "to_7"), (8, "to_30"), (30, "to_30"), (31, "over_30")],
)
def test_late_invoices_are_sorted_by_the_days_since_they_were_due(
    days: int, group: str
) -> None:
    assert waited(MONDAY, day(days)) == group


def review(state: str, **more: Any) -> Any:
    facts = dict(
        state=state, reasons=(), payer_code="SCHEME", invoice=None, due_on=MONDAY,
        delivered_on=MONDAY, expected_amount_minor=1000, expected_currency="INR",
    )  # fmt: skip
    return Row(**{**facts, **more})


def test_money_is_kept_apart_by_payer_and_currency() -> None:
    low = Row(amount_minor=700, currency="INR")
    reviews = [
        review("overdue"),
        review("mismatch", invoice=low, reasons=("invoice_amount",)),
        review("overdue", expected_currency="USD"),
        review("unavailable", expected_amount_minor=None, expected_currency=None),
    ]
    found = figures(reviews)
    inr, usd = found.payers
    assert (inr.sessions, inr.expected_minor, inr.late_minor, inr.under_minor) == (
        2, 2000, 1000, 300,
    )  # fmt: skip
    assert (usd.currency, usd.sessions, usd.late_minor) == ("USD", 1, 1000)
    assert [(one.reason, one.count) for one in found.reasons] == [("invoice_amount", 1)]
    assert found.without_price == 1
    assert [(o.days, o.currency, o.sessions) for o in late(reviews, day(9))] == [
        ("to_30", "INR", 1),
        ("to_30", "USD", 1),
    ]
