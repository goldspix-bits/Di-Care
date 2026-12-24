"""Wire contract for rates and their changes, version 1."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from app.finance.contracts.pricing import Code, ServiceDisposition
from app.finance.expenses.contracts import Reference
from app.sessions.contracts import CommandReceipt, Model, Reason

CONTRACT_VERSION = "1.0.0"

Amount = Annotated[int, Field(ge=0, le=10**15, strict=True)]


class RateExtra(Model):
    """Something the contract allows to charge on top. It is shown, not compared."""

    code: Code
    amount_minor: Amount


class RatePrice(Model):
    """`effective_until` is the first day without this price."""

    requested_at: AwareDatetime
    amount_minor: Amount
    source_ref: Reference
    inclusions: Annotated[tuple[Code, ...], Field(max_length=20)] = ()
    extras: Annotated[tuple[RateExtra, ...], Field(max_length=20)] = ()
    effective_from: date
    effective_until: date | None = None

    @model_validator(mode="after")
    def in_order(self) -> "RatePrice":
        if self.effective_until and self.effective_until <= self.effective_from:
            raise ValueError("The end is after the start")
        return self


class RateRequest(RatePrice):
    """A price for something that has none on these days."""

    setting: Code
    payer: Code
    contract: Code
    package: Code
    service: Code
    disposition: ServiceDisposition
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]


class RateEndRequest(Model):
    """`effective_from` is the first day without the rate. Today at the earliest."""

    requested_at: AwareDatetime
    source_ref: Reference
    effective_from: date


class RateDecisionRequest(Model):
    """Needs a proof for `finance.rate.decide` on `rate/{id}`."""

    decided_at: AwareDatetime
    verdict: Literal["approve", "reject"]
    reason: Reason
    proof_id: UUID


class RateLine(Model):
    setting: str
    payer: str
    contract: str
    package: str
    service: str
    disposition: ServiceDisposition


class ServiceRate(RateLine):
    rate_id: UUID
    package_version: int
    amount_minor: int
    currency: str
    effective_from: date
    effective_until: date | None
    source_ref: str | None
    inclusions: tuple[str, ...]
    extras: tuple[RateExtra, ...]


class RateDecision(Model):
    verdict: Literal["approve", "reject"]
    reason: str
    decided_by: UUID
    acting_for: UUID | None
    decided_at: datetime


class RateChange(RateLine):
    change_id: UUID
    kind: Literal["add", "replace", "end"]
    replaces_id: UUID | None
    present_amount_minor: int | None
    amount_minor: int | None
    currency: str | None
    effective_from: date
    effective_until: date | None
    source_ref: str
    inclusions: tuple[str, ...]
    extras: tuple[RateExtra, ...]
    state: Literal["open", "approved", "rejected"]
    requested_by: UUID
    requested_at: datetime
    decision: RateDecision | None


class RateResult(Model):
    receipt: CommandReceipt
    change: RateChange


class RateBoard(Model):
    """`unpriced` names what a delivered session could need today and has no rate."""

    today: date
    rates: tuple[ServiceRate, ...]
    changes: tuple[RateChange, ...]
    unpriced: tuple[RateLine, ...]
