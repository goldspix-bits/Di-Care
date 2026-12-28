from dataclasses import replace
from datetime import date
from typing import Any

import pytest

from app.finance.comparison.rules import (
    Delivered,
    Expected,
    Invoice,
    Outcome,
    compare,
    is_overdue,
)

DAY = date(2026, 1, 5)
SESSION = Delivered("delivered", DAY, "FIRST")
TERMS = Expected("HD-FIRST", 7, 250_000, "INR")
BILL = Invoice(DAY, "HD-FIRST", 250_000, "INR", "FIRST")


def outcome(
    session: Delivered = SESSION,
    terms: Expected | None = TERMS,
    *lines: Invoice,
    booked: date = DAY,
) -> Outcome:
    return compare(session, booked, terms, lines)


def test_an_agreeing_invoice_matches() -> None:
    assert outcome(SESSION, TERMS, BILL) == Outcome(
        "matched", (), (), date(2026, 1, 12)
    )


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"amount_minor": 249_999}, "invoice_amount"),
        ({"amount_minor": 0}, "invoice_amount"),
        ({"code": "HD-REPEAT"}, "invoice_code"),
        ({"service_date": date(2026, 1, 6)}, "invoice_date"),
        ({"ownership": "BYO"}, "invoice_ownership"),
    ],
)
def test_each_difference_has_its_own_reason(
    change: dict[str, Any], reason: str
) -> None:
    found = outcome(SESSION, TERMS, replace(BILL, **change))
    assert (found.state, found.reasons) == ("mismatch", (reason,))


def test_different_currencies_never_compare_amounts() -> None:
    dollars = replace(BILL, currency="USD", amount_minor=3)
    assert outcome(SESSION, TERMS, dollars).reasons == ("invoice_currency",)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"amount_minor": None}, "missing_amount"),
        ({"currency": None}, "missing_currency"),
        ({"ownership": None}, "missing_invoice_ownership"),
    ],
)
def test_a_missing_invoice_fact_is_unknown_and_not_agreement(
    change: dict[str, Any], reason: str
) -> None:
    found = outcome(SESSION, TERMS, replace(BILL, **change))
    assert (found.state, found.reasons) == ("unavailable", (reason,))


def test_an_amount_without_its_currency_differs_from_nothing() -> None:
    found = outcome(SESSION, TERMS, replace(BILL, amount_minor=3_000, currency=None))
    assert (found.state, found.reasons) == ("unavailable", ("missing_currency",))


def test_a_known_difference_outranks_a_missing_fact_and_keeps_both() -> None:
    bill = replace(BILL, amount_minor=None, code="OTHER")
    found = outcome(SESSION, TERMS, bill)
    assert found.state == "mismatch"
    assert found.reasons == ("invoice_code", "missing_amount")


def test_missing_care_or_price_facts_route_to_review() -> None:
    unscanned = replace(SESSION, ownership=None)
    assert outcome(unscanned, None, BILL).reasons == ("missing_scan",)
    assert outcome(SESSION, None, BILL).reasons == ("missing_terms",)
    unpriced = replace(TERMS, amount_minor=None, currency=None)
    found = outcome(SESSION, unpriced, BILL)
    assert (found.state, found.reasons) == ("unavailable", ("missing_rate",))
    # The code is still known, so a wrong one is still reported.
    wrong = outcome(SESSION, unpriced, replace(BILL, code="OTHER"))
    assert (wrong.state, wrong.reasons) == (
        "mismatch",
        ("invoice_code", "missing_rate"),
    )


def test_no_invoice_is_pending_until_terms_are_unknown() -> None:
    assert outcome() == Outcome("pending", (), (), date(2026, 1, 12))
    unknown = outcome(SESSION, None)
    assert (unknown.state, unknown.reasons, unknown.due_on) == (
        "unavailable",
        ("missing_terms",),
        None,
    )
    # A missing rate does not stop the wait for an invoice, but it is shown.
    unpriced = outcome(SESSION, replace(TERMS, amount_minor=None, currency=None))
    assert (unpriced.state, unpriced.reasons) == ("pending", ("missing_rate",))


def test_pending_lasts_through_the_due_date() -> None:
    due = date(2026, 1, 12)
    assert not is_overdue("pending", due, due)
    assert is_overdue("pending", due, date(2026, 1, 13))
    assert not is_overdue("matched", due, date(2026, 2, 1))
    assert not is_overdue("unavailable", None, date(2026, 2, 1))


def test_a_booking_difference_is_information_only() -> None:
    found = outcome(SESSION, TERMS, BILL, booked=date(2026, 1, 4))
    assert found == Outcome("matched", (), ("booking_date",), date(2026, 1, 12))


def test_a_replaced_dialyzer_is_noted_and_the_first_one_compared() -> None:
    found = outcome(replace(SESSION, replaced=True), TERMS, BILL)
    assert (found.state, found.notes) == ("matched", ("dialyzer_replaced",))


def test_care_that_was_not_delivered_must_not_be_billed() -> None:
    absent = Delivered("undelivered", None, None)
    assert outcome(absent, None, BILL).reasons == ("not_delivered",)
    assert outcome(absent, None, BILL).state == "mismatch"
    running = Delivered("open", None, None)
    found = outcome(running, None, BILL)
    assert (found.state, found.reasons) == ("unavailable", ("not_finished",))


def test_two_invoices_for_one_session_are_never_chosen_between() -> None:
    found = outcome(SESSION, TERMS, BILL, BILL)
    assert (found.state, found.reasons) == ("unavailable", ("multiple_invoices",))


def test_several_invoices_are_named_whatever_became_of_the_session() -> None:
    for care, reason in (
        ("undelivered", "not_delivered"),
        ("open", "not_finished"),
    ):
        session = Delivered(care, None, None)  # type: ignore[arg-type]
        found = compare(session, DAY, None, (BILL, BILL))
        assert found.reasons == (reason, "multiple_invoices")
