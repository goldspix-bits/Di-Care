"""Wire contract for invoice observations and billing reviews, version 1."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from app.finance.comparison.rules import Reason
from app.finance.contracts.pricing import Code, ServiceDisposition
from app.sessions.contracts import CommandReceipt, Model

CONTRACT_VERSION = "1.0.0"

SourceRef = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_./-]{0,79}$")
]
ReviewState = Literal["pending", "overdue", "matched", "mismatch", "unavailable"]


class InvoiceLine(Model):
    """What the billing system shows. Null means that the source does not say."""

    source: Code
    line_ref: SourceRef
    revision: Annotated[int, Field(strict=True, gt=0, lt=2**31)]
    source_booking_id: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    service_date: date
    code: Code
    amount_minor: Annotated[int, Field(strict=True, ge=0, lt=2**63)] | None
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")] | None
    ownership: ServiceDisposition | None


class InvoiceImport(Model):
    occurred_at: AwareDatetime
    lines: Annotated[tuple[InvoiceLine, ...], Field(min_length=1, max_length=500)]

    @model_validator(mode="after")
    def distinct_revisions(self) -> "InvoiceImport":
        keys = {(line.source, line.line_ref, line.revision) for line in self.lines}
        if len(keys) != len(self.lines):
            raise ValueError("Send each line revision once")
        return self


class CompareRequest(Model):
    """Compare every finished session booked for one day."""

    occurred_at: AwareDatetime
    service_date: date


class InvoiceView(Model):
    source: str
    line_ref: str
    revision: int
    service_date: date
    code: str
    amount_minor: int | None
    currency: str | None
    ownership: ServiceDisposition | None
    received_at: datetime


class Review(Model):
    """The current comparison. `invoice` is null when none or several exist."""

    session_id: UUID
    source_booking_id: str
    booked_service: str
    payer_code: str
    booked_date: date
    delivered_on: date | None
    ownership: ServiceDisposition | None
    revision: int
    state: ReviewState
    reasons: tuple[Reason, ...]
    notes: tuple[Literal["booking_date"], ...]
    due_on: date | None
    expected_code: str | None
    expected_amount_minor: int | None
    expected_currency: str | None
    rate_revision: UUID | None
    invoice: InvoiceView | None
    compared_at: datetime
    # The first dialyzer is compared. Another one followed during the session.
    dialyzer_replaced: bool = False


class PastComparison(Model):
    revision: int
    state: Literal["pending", "matched", "mismatch", "unavailable"]
    reasons: tuple[Reason, ...]
    compared_at: datetime


class ReviewDetail(Model):
    """Every invoice revision and comparison, the oldest first."""

    review: Review
    invoices: tuple[InvoiceView, ...]
    history: tuple[PastComparison, ...]


class ImportResult(Model):
    """`unchanged` counts line revisions that were already known."""

    receipt: CommandReceipt
    added: int
    unchanged: int
    reviews: tuple[Review, ...]


class CompareResult(Model):
    receipt: CommandReceipt
    service_date: date
    sessions: int


class ReviewPage(Model):
    """`counts` covers every session compared in the scope, not only this page."""

    counts: dict[ReviewState, int]
    reviews: tuple[Review, ...]
    next_cursor: str | None
