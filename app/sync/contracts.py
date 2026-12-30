"""Wire contract for device replay, version 1."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from app.centre.readings.contracts import ReadingRequest
from app.centre.writer.contracts import HoldRequest
from app.sessions.contracts import CommandReceipt, Model, Quantity, Reason
from app.stock.issue.contracts import KitRecipe, LotView, SerialView, UseRequest

CONTRACT_VERSION = "1.1.0"

Status = Literal["accepted", "contested", "quarantined", "conflict", "retry"]


class UseEvent(Model):
    kind: Literal["use"]
    session_id: UUID
    request: UseRequest


class ReadingEvent(Model):
    kind: Literal["reading"]
    request: ReadingRequest


class HoldEvent(Model):
    kind: Literal["hold"]
    loop_id: UUID
    request: HoldRequest


class DeviceEvent(Model):
    """`event_id` was made on the device and never changes. A release is no event."""

    sequence: Annotated[int, Field(strict=True, gt=0, lt=2**63)]
    event_id: UUID
    recorded_by: UUID
    body: Annotated[UseEvent | ReadingEvent | HoldEvent, Field(discriminator="kind")]


class SyncRequest(Model):
    events: Annotated[tuple[DeviceEvent, ...], Field(min_length=1, max_length=50)]
    proof: Annotated[
        str | None,
        Field(
            min_length=32,
            max_length=128,
            description="The secret of this device. Its SHA-256 was registered at "
            "enrolment, or is registered now by the first one that sends it.",
        ),
    ] = None

    @model_validator(mode="after")
    def keep_the_order(self) -> "SyncRequest":
        order = [event.sequence for event in self.events]
        if order != sorted(set(order)):
            raise ValueError("Send events once, in the order of their sequence")
        return self


class EventResult(Model):
    """Final, except `retry`. After `conflict` the device still has its event."""

    sequence: int
    event_id: UUID
    status: Status
    reason: str | None


class SyncResult(Model):
    results: tuple[EventResult, ...]


class DeviceRequest(Model):
    """`key_ref` says where the key is kept. Never send the key."""

    occurred_at: AwareDatetime
    key_ref: Annotated[str, Field(pattern=r"^[A-Za-z0-9/_.:-]{1,128}$")]
    proof_hash: Annotated[
        str | None,
        Field(
            pattern=r"^[0-9a-f]{64}$",
            description="SHA-256 of the secret that the device sends with its events.",
        ),
    ] = None


class RevokeRequest(Model):
    occurred_at: AwareDatetime
    reason: Reason


class DeviceResult(Model):
    receipt: CommandReceipt
    device_id: UUID


class QuarantinedEvent(Model):
    device_id: UUID
    sequence: int
    event_id: UUID
    kind: str
    recorded_by: UUID
    occurred_at: datetime
    received_at: datetime
    reason: str


class Quarantine(Model):
    """`waiting` counts events that were saved but not yet carried out."""

    events: tuple[QuarantinedEvent, ...]
    total: int
    waiting: int
    oldest_received_at: datetime | None


class RunningSession(Model):
    """A session that has started and has no dialyzer use yet."""

    session_id: UUID
    version: int
    source_booking_id: str
    service_date: date
    patient_ref: str
    patient_id: UUID
    station_id: UUID | None
    started_at: Annotated[
        datetime | None,
        Field(
            description="No dialyzer was used before",
            exclude_if=lambda v: v is None,
        ),
    ] = None


class CopiedBooking(Model):
    """Not started. A device never starts it, and can only enter it from paper."""

    session_id: UUID
    source_booking_id: str
    service_date: date
    shift_code: str
    patient_ref: str
    patient_id: UUID


class CopiedMeter(Model):
    """`maximum` is the limit of the loop's current policy, if it has one."""

    meter_id: UUID
    kind: str
    unit: str
    loop_id: UUID | None
    maximum: Quantity | None
    last_hold_id: Annotated[
        UUID | None,
        Field(
            description="The newest hold of its loop. A reading names it",
            exclude_if=lambda v: v is None,
        ),
    ] = None


class WorkingCopy(Model):
    """What a device needs to scan while the server cannot be reached.

    The server still decides about each use when it arrives. `complete` is false
    if there was more than one copy may hold.
    """

    taken_at: datetime
    sessions: tuple[RunningSession, ...]
    kits: tuple[KitRecipe, ...]
    serials: tuple[SerialView, ...]
    lots: tuple[LotView, ...]
    complete: bool
    # From yesterday until the day after tomorrow at this place.
    booked: tuple[CopiedBooking, ...] = ()
    stations: tuple[UUID, ...] = ()
    meters: tuple[CopiedMeter, ...] = ()
    # Running, with a dialyzer on record. Only their end is missing.
    scanned: tuple[RunningSession, ...] = ()
    timezone: Annotated[
        str | None,
        Field(
            description="Where the day changes for an expiry date",
            exclude_if=lambda v: v is None,
        ),
    ] = None


class DeviceView(Model):
    """`quarantined` counts its events that a person has to look at."""

    device_id: UUID
    enrolled_at: datetime
    enrolled_by: UUID
    revoked_at: datetime | None
    last_received_at: datetime | None
    quarantined: int


class DeviceList(Model):
    """Working devices first. `more` says that older ones are not shown."""

    devices: tuple[DeviceView, ...]
    more: bool
