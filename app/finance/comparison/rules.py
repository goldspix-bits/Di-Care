"""Compare one delivered session with its price and invoice, without any storage.

The delivered session is the reference. A missing fact is reported and never
treated as zero or as agreement. A difference from the booking is information.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

Care = Literal["delivered", "undelivered", "open"]
State = Literal["pending", "matched", "mismatch", "unavailable"]
Reason = Literal[
    "not_delivered",
    "not_finished",
    "multiple_invoices",
    "invoice_ownership",
    "invoice_code",
    "invoice_date",
    "invoice_amount",
    "invoice_currency",
    "missing_scan",
    "missing_terms",
    "missing_rate",
    "missing_invoice_ownership",
    "missing_amount",
    "missing_currency",
]
Note = Literal["booking_date", "dialyzer_replaced"]


@dataclass(frozen=True)
class Delivered:
    """`day` is the site date on which care started. `ownership` is the first dialyzer's."""

    care: Care
    day: date | None
    ownership: str | None
    replaced: bool = False


@dataclass(frozen=True)
class Expected:
    """The mapped service and its approved price. No price means no exact rate."""

    code: str
    due_days: int
    amount_minor: int | None
    currency: str | None


@dataclass(frozen=True)
class Invoice:
    """The latest revision of one source line."""

    service_date: date
    code: str
    amount_minor: int | None
    currency: str | None
    ownership: str | None


@dataclass(frozen=True)
class Outcome:
    state: State
    reasons: tuple[Reason, ...]
    notes: tuple[Note, ...]
    due_on: date | None


def compare(
    session: Delivered,
    booked: date,
    expected: Expected | None,
    invoices: Sequence[Invoice],
) -> Outcome:
    # Neither of several is shown, so whoever reads this has to hear of them.
    several: tuple[Reason, ...] = ("multiple_invoices",) if len(invoices) > 1 else ()
    if session.care == "undelivered":
        return Outcome("mismatch", ("not_delivered", *several), (), None)
    if session.care == "open" or session.day is None:
        return Outcome("unavailable", ("not_finished", *several), (), None)
    notes: tuple[Note, ...] = ("booking_date",) if booked != session.day else ()
    if session.replaced:
        notes += ("dialyzer_replaced",)
    due = session.day + timedelta(days=expected.due_days) if expected else None
    different: list[Reason] = []
    missing: list[Reason] = []
    if session.ownership is None:
        missing.append("missing_scan")
    elif expected is None:
        # Terms depend on the ownership, so without a scan only the scan is missing.
        missing.append("missing_terms")
    elif expected.amount_minor is None:
        missing.append("missing_rate")
    if not invoices:
        state: State = "unavailable" if due is None else "pending"
        return Outcome(state, tuple(missing), notes, due)
    if several:
        return Outcome("unavailable", (*missing, *several), notes, due)
    (invoice,) = invoices
    if invoice.ownership is None:
        missing.append("missing_invoice_ownership")
    elif session.ownership is not None and invoice.ownership != session.ownership:
        different.append("invoice_ownership")
    if expected is not None and invoice.code != expected.code:
        different.append("invoice_code")
    if invoice.service_date != session.day:
        different.append("invoice_date")
    if invoice.amount_minor is None:
        missing.append("missing_amount")
    if invoice.currency is None:
        missing.append("missing_currency")
    if expected is not None and expected.amount_minor is not None:
        # Amounts say nothing about each other, unless the currency is the same.
        if invoice.currency is None:
            pass
        elif invoice.currency != expected.currency:
            different.append("invoice_currency")
        elif invoice.amount_minor not in (None, expected.amount_minor):
            different.append("invoice_amount")
    if different:
        return Outcome("mismatch", (*different, *missing), notes, due)
    if missing:
        return Outcome("unavailable", tuple(missing), notes, due)
    return Outcome("matched", (), notes, due)


def is_overdue(state: str, due_on: date | None, today: date) -> bool:
    """A missing invoice is pending through its due date and overdue the next day."""
    return state == "pending" and due_on is not None and today > due_on
