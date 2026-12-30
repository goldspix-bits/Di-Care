"""Wire contract for readings and the release of a loop, version 1."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from app.centre.guard.service import Readiness
from app.centre.writer.contracts import Unit
from app.sessions.contracts import CommandReceipt, Model, Quantity, Reason

CONTRACT_VERSION = "1.1.0"

Review = Literal["wrong_unit", "counter_reset", "future"]


class ReadingRequest(Model):
    """The value as it was shown, in the unit that was shown. Never convert it."""

    meter_id: UUID
    value: Quantity
    unit: Unit
    captured_at: AwareDatetime
    known_holds: Annotated[
        tuple[UUID, ...],
        Field(
            # As many as a list for a tablet has meters.
            max_length=1000,
            description="`last_hold_id` of the loops that the device knew when this was"
            " entered. Only a reading that names the last hold of its loop can soon"
            " release it, because the clock of a device can be wrong",
            exclude_if=lambda v: not v,
        ),
    ] = ()


class ReadingResult(Model):
    """`review` says why the value cannot be used. `held` means that it stops the loop."""

    receipt: CommandReceipt
    reading_id: UUID
    review: Review | None
    held: bool


class OpenHold(Model):
    hold_id: UUID
    policy_version: str
    opened_at: datetime


class Check(Model):
    """One reading that the site's policy asks for, with the last one received."""

    kind: str
    unit: str
    maximum: Quantity
    max_age_minutes: int
    reading_id: UUID | None
    value: Quantity | None
    reading_unit: str | None
    captured_at: datetime | None
    review: Review | None


class OnLoop(Model):
    """A session that runs on this loop now."""

    session_id: UUID
    station_id: UUID
    source_booking_id: str
    patient_ref: str


class LoopView(Model):
    """Everything a person needs to decide. The release checks it all again."""

    loop_id: UUID
    loop_version: int
    readiness: Readiness
    policy_revision: int | None
    checked_at: datetime
    holds: tuple[OpenHold, ...]
    checks: tuple[Check, ...]
    # Null for a caller who may not read sessions.
    running: tuple[OnLoop, ...] | None = None
    ready_for_seconds: Annotated[
        int | None,
        Field(
            ge=0,
            description="Seconds until a released loop needs a new release, contact"
            " or reading",
            exclude_if=lambda v: v is None,
        ),
    ] = None
    last_hold_id: Annotated[
        UUID | None,
        Field(
            description="The newest hold, also if it was closed. A reading names it",
            exclude_if=lambda v: v is None,
        ),
    ] = None


class ReleaseRequest(Model):
    """Name one reading for each check, and a proof for `loop.release` on this loop."""

    released_at: AwareDatetime
    policy_revision: Annotated[int, Field(strict=True, gt=0, lt=2**31)]
    readings: Annotated[tuple[UUID, ...], Field(min_length=1, max_length=50)]
    proof_id: UUID
    reason: Reason


class ReleaseResult(Model):
    receipt: CommandReceipt
    loop_id: UUID
    loop_version: int
    valid_until: datetime
