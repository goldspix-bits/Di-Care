"""Wire contract for roster commits and session outcomes, version 1."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.centre.guard.service import Readiness
from app.finance.contracts.pricing import ServiceDisposition
from app.sessions.lifecycle import State

CONTRACT_VERSION = "1.0.0"

# Reasons are codes, so free text about a patient cannot enter the event record.
Reason = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
Quantity = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,14}(\.[0-9]{1,6})?$")]
Version = Annotated[int, Field(gt=0, lt=2**63)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StartRequest(_Model):
    occurred_at: AwareDatetime
    station_id: UUID
    loop_id: UUID
    loop_version: Version
    patient_confirmed: Literal[True]


class FinishRequest(_Model):
    occurred_at: AwareDatetime
    outcome: Literal["completed", "shortened"]
    reason: Reason | None = None

    @model_validator(mode="after")
    def explain_shortening(self) -> "FinishRequest":
        if self.outcome == "shortened" and self.reason is None:
            raise ValueError("A shortened session needs a reason")
        return self


class OpenedSupply(_Model):
    """A supply opened for care that was not delivered, in the item's base unit."""

    line_id: UUID
    item_id: UUID
    lot_id: UUID
    quantity: Quantity

    @model_validator(mode="after")
    def positive(self) -> "OpenedSupply":
        if Decimal(self.quantity) <= 0:
            raise ValueError("An opened quantity must be positive")
        return self


class UndeliveredRequest(_Model):
    occurred_at: AwareDatetime
    outcome: Literal["cancelled", "missed"]
    reason: Reason
    opened: Annotated[tuple[OpenedSupply, ...], Field(max_length=200)] = ()

    @model_validator(mode="after")
    def distinct_lines(self) -> "UndeliveredRequest":
        if len({line.line_id for line in self.opened}) != len(self.opened):
            raise ValueError("Each opened line needs its own identity")
        return self


class CommandReceipt(_Model):
    event_id: UUID
    accepted_at: datetime


class ImportBatch(_Model):
    id: UUID
    source: str
    source_date: date
    received_at: datetime
    checksum: str


class CommitResult(_Model):
    """`bookings` counts distinct bookings in the file, new or already known."""

    receipt: CommandReceipt
    batch: ImportBatch
    bookings: int


class Disposition(_Model):
    """`status` is review while any reason remains."""

    revision: int
    status: Literal["review", "confirmed"]
    ownership: ServiceDisposition | None
    rate_revision: UUID | None
    review_reasons: tuple[Literal["missing_scan", "missing_rate"], ...]


class SessionView(_Model):
    session_id: UUID
    booking_id: UUID
    source_booking_id: str
    service_date: date
    shift_code: str
    patient_ref: str
    patient_id: UUID
    booked_service: str
    payer_code: str
    state: State
    version: int
    station_id: UUID | None
    loop_version: int | None
    started_at: datetime | None
    ended_at: datetime | None
    reason: str | None
    opened: tuple[OpenedSupply, ...]
    disposition: Disposition | None


class SessionResult(_Model):
    receipt: CommandReceipt
    session: SessionView


class RosterPage(_Model):
    """`counts` covers the whole filtered roster, not only this page."""

    service_date: date
    counts: dict[State, int]
    sessions: tuple[SessionView, ...]
    next_cursor: str | None


class StationView(_Model):
    station_id: UUID
    loop_id: UUID
    loop_version: int
    readiness: Readiness


class StationList(_Model):
    stations: tuple[StationView, ...]
