"""Wire contract for stock counts and variance cases, version 1."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    Field,
    StringConstraints,
    model_validator,
)

from app.sessions.contracts import CommandReceipt, Model, Quantity, Reason
from app.stock.counts.rules import Reason as VarianceReason

CONTRACT_VERSION = "1.0.0"

SignedAmount = Annotated[
    str, StringConstraints(pattern=r"^-?[0-9]{1,40}(\.[0-9]{1,6})?$")
]


def _exact_in_browsers(value: int) -> int:
    """Above this a browser rounds the number, so the amount may not be the one typed."""
    if value >= 2**53:
        raise ValueError("The amount is too large")
    return value


class UnitCost(Model):
    """Minor units, such as paise, for one base unit."""

    minor: Annotated[
        int, Field(strict=True, ge=0, lt=2**63), AfterValidator(_exact_in_browsers)
    ]
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]


class CountedLine(Model):
    """What was physically there, in the item's base unit. Zero is a valid count."""

    item_id: UUID
    lot_id: UUID
    observed: Quantity
    unit_cost: UnitCost | None = None
    reported_cause: Reason | None = None


class CountRequest(Model):
    """`counted_at` is the cutoff. Movements that happened later are left out."""

    counted_at: AwareDatetime
    lines: Annotated[tuple[CountedLine, ...], Field(min_length=1, max_length=500)]

    @model_validator(mode="after")
    def distinct_lots(self) -> "CountRequest":
        if len({line.lot_id for line in self.lines}) != len(self.lines):
            raise ValueError("Count each lot once")
        return self


class VarianceCase(Model):
    case_id: UUID
    count_id: UUID
    line_id: UUID
    item_id: UUID
    item_code: str
    lot_id: UUID
    lot_code: str
    base_unit: str
    delta: SignedAmount
    exposure_minor: SignedAmount | None
    currency: str | None
    reasons: tuple[VarianceReason, ...]
    owner_id: UUID
    due_at: datetime
    state: Literal["open"]
    counted_at: datetime
    opened_at: datetime


class CountLine(Model):
    """`delta` is observed minus expected. `late_movements` arrived after the count
    was recorded but happened before its cutoff. They never change `expected`."""

    line_id: UUID
    item_id: UUID
    item_code: str
    lot_id: UUID
    lot_code: str
    base_unit: str
    expected: SignedAmount
    observed: Quantity
    delta: SignedAmount
    unit_cost_minor: int | None
    currency: str | None
    exposure_minor: SignedAmount | None
    reported_cause: str | None
    movements: int
    late_movements: int
    case_id: UUID | None


class CountView(Model):
    """`source_version` identifies the exact set of movements that was compared."""

    count_id: UUID
    counted_at: datetime
    business_date: date
    recorded_at: datetime
    source_version: str
    value_threshold_minor: int | None
    lines: tuple[CountLine, ...]


class CountResult(Model):
    receipt: CommandReceipt
    count: CountView


class CasePage(Model):
    """`open_cases` counts every open case in the scope, not only this page."""

    open_cases: int
    cases: tuple[VarianceCase, ...]
    next_cursor: str | None
