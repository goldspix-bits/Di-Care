"""Wire contract for the centre summary, version 1."""

from app.reporting.metrics.contracts import MetricRun
from app.sessions.contracts import Model
from app.stock.counts.contracts import SignedAmount, VarianceCase

CONTRACT_VERSION = "1.0.0"


class Exposure(Model):
    """An estimate in the smallest currency unit, never a loss or a saving."""

    currency: str
    minor: SignedAmount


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


class SummaryResult(Model):
    """`digest` is the SHA-256 of the summary. The PDF prints the same value."""

    digest: str
    summary: Summary
