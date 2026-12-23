"""Wire contract for the centre summary, version 1."""

from datetime import date, datetime
from typing import Literal

from app.finance.comparison.rules import Reason
from app.reporting.metrics.contracts import MetricRun
from app.sessions.contracts import Model
from app.stock.counts.contracts import SignedAmount, VarianceCase

CONTRACT_VERSION = "1.1.0"


class Exposure(Model):
    """An estimate in the smallest currency unit, never a loss or a saving."""

    currency: str
    minor: SignedAmount


class BillingCounts(Model):
    matched: int
    pending: int
    overdue: int
    mismatch: int
    unavailable: int


class BillingItem(Model):
    """One session whose billing needs review. Null means unknown or no invoice."""

    source_booking_id: str
    booked_date: date
    delivered_on: date | None
    state: Literal["overdue", "mismatch", "unavailable"]
    reasons: tuple[Reason, ...]
    due_on: date | None
    expected_amount_minor: int | None
    expected_currency: str | None
    invoiced_amount_minor: int | None
    invoiced_currency: str | None


class Billing(Model):
    """Billing results as they stood at the cutoff.

    `week` counts the sessions of this week. `items` lists every session that
    still needed review, from any week, and `outstanding` counts them.
    `not_compared` counts delivered sessions of this week without a comparison.
    """

    week: BillingCounts
    not_compared: int
    outstanding: int
    items: tuple[BillingItem, ...]
    last_compared: datetime | None


class Summary(Model):
    """One frozen metric run and the stock variances open at its cutoff.

    Quantities are listed for each case and never added, because their units
    differ. `without_cost` counts the cases that `exposure` cannot include.
    """

    site_code: str
    timezone: str
    run: MetricRun
    opened_in_week: int
    outstanding: int
    past_due: int
    without_cost: int
    exposure: tuple[Exposure, ...]
    cases: tuple[VarianceCase, ...]
    billing: Billing


class SummaryResult(Model):
    """`digest` is the SHA-256 of the summary. The PDF prints the same value."""

    digest: str
    summary: Summary
