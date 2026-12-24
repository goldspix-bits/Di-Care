"""Wire contract for patients who come without a booking, version 1."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StringConstraints

from app.sessions.contracts import CommandReceipt, Model, Reason

CONTRACT_VERSION = "1.0.0"

# The roster applies its own rules to these texts as well.
Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)
]


class WalkInRequest(Model):
    """`service_date` is today or yesterday at this place."""

    recorded_at: AwareDatetime
    service_date: date
    shift_code: Text
    patient_ref: Text
    booked_service: Text
    payer_code: Text
    reason: Reason


class WalkInResult(Model):
    receipt: CommandReceipt
    session_id: UUID
    # Stands where the number of the booking stands otherwise.
    source_booking_id: str


class MatchDecision(Model):
    """`same`: the booking is this walk-in. `other`: it gets a session of its own."""

    decided_at: AwareDatetime
    verdict: Literal["same", "other"]
    reason: Reason


class MatchResult(Model):
    receipt: CommandReceipt


class WalkIn(Model):
    session_id: UUID
    source_booking_id: str
    service_date: date
    shift_code: str
    patient_ref: str
    state: str
    reason: str
    recorded_at: datetime
    recorded_by: UUID
    # The number of the booking that turned out to be this walk-in.
    linked_booking: str | None


class Match(Model):
    """A booking that waits. It is not on the roster until somebody decides."""

    booking_id: UUID
    source_booking_id: str
    shift_code: str
    booked_service: str
    payer_code: str
    walk_in: WalkIn


class WalkIns(Model):
    """Walk-ins of the last seven days, and every booking that waits. The choices are
    what the last rosters used."""

    today: date
    walk_ins: tuple[WalkIn, ...]
    waiting: tuple[Match, ...]
    shifts: Annotated[tuple[str, ...], Field(max_length=100)]
    services: Annotated[tuple[str, ...], Field(max_length=100)]
    payers: Annotated[tuple[str, ...], Field(max_length=100)]
