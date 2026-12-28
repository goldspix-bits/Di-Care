"""Wire contract for loop holds and writer contact, version 1."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import AwareDatetime, Field, StringConstraints

from app.centre.guard.service import Readiness
from app.sessions.contracts import CommandReceipt, Model, Quantity

CONTRACT_VERSION = "1.1.0"

PolicyVersion = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._-]{1,64}$")]
Kind = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
Unit = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9%/._-]{1,16}$")]


class DeviceCentre(Model):
    operator_id: UUID
    site_id: UUID
    entity_id: UUID | None


class HoldRequest(Model):
    """A reading that a device already judged to be over the limit it held.

    The server accepts the hold without judging the reading again. A normal
    reading is no reason to send one, and never closes one.
    """

    device_id: UUID
    observed_at: AwareDatetime
    policy_version: PolicyVersion
    kind: Kind
    value: Quantity
    unit: Unit
    limit: Quantity
    # Left out when missing, so that a hold from before keeps its exact content.
    centre: Annotated[
        DeviceCentre | None,
        Field(description="Where the device belongs", exclude_if=lambda v: v is None),
    ] = None
    recorded_by: Annotated[
        UUID | None,
        Field(description="Who read the meter", exclude_if=lambda v: v is None),
    ] = None
    also_recorded_by: Annotated[
        UUID | None,
        Field(
            description="Somebody else whom the device names as the reader. Neither"
            " can release the hold",
            exclude_if=lambda v: v is None,
        ),
    ] = None


class HoldResult(Model):
    receipt: CommandReceipt
    hold_id: UUID
    loop_id: UUID


class ContactRequest(Model):
    """`pending` counts the events still waiting on the device, holds included.

    `sequence` rises with every report. `holds` names holds that the device still
    shows, so that it can learn which ones were released.
    """

    device_id: UUID
    sequence: Annotated[int, Field(strict=True, gt=0, lt=2**63)]
    pending: Annotated[int, Field(strict=True, ge=0, lt=2**31)]
    holds: Annotated[tuple[UUID, ...], Field(max_length=50)] = ()
    last_contact: Annotated[
        AwareDatetime | None,
        Field(
            description="`contact_at` of the answer before. Only with it can a report"
            " renew the lease, because nothing else says how old the report is"
        ),
    ] = None
    proof: Annotated[
        str | None,
        Field(
            description="The secret of the designated device. Never stored or logged",
            pattern=r"^[0-9a-f]{64}$",
            repr=False,
        ),
    ] = None


class ContactResult(Model):
    """True only at `checked_at`. Never save it to decide a later start."""

    loop_id: UUID
    loop_version: int
    readiness: Readiness
    checked_at: datetime
    lease_until: datetime
    released: tuple[UUID, ...]
    contact_at: datetime | None = None
