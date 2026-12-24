"""Wire contract for tablets, scanners and printers, version 1."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, StringConstraints

from app.sessions.contracts import CommandReceipt, Model, Reason

CONTRACT_VERSION = "1.0.0"

AssetTag = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_upper=True,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9/_.-]{0,63}$",
    ),
]
Courier = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
HardwareKind = Literal["tablet", "scanner", "printer"]


class HardwareRequest(Model):
    recorded_at: AwareDatetime
    asset_tag: AssetTag
    kind: HardwareKind
    state: Literal["in_use", "spare"]


class HardwareFault(Model):
    """`fault_at` is when it failed. The targets count from the report."""

    recorded_at: AwareDatetime
    asset_tag: AssetTag
    fault_at: AwareDatetime
    diagnosis: Reason


class AcknowledgeRequest(Model):
    recorded_at: AwareDatetime


class ReplacementSent(Model):
    """A spare of the same kind from this place."""

    recorded_at: AwareDatetime
    asset_tag: AssetTag
    courier: Courier
    eta: AwareDatetime


class ReplacementTested(Model):
    """The replacement works at the centre. Each test that its kind needs was done."""

    recorded_at: AwareDatetime
    scanned: bool = False
    printed: bool = False
    synced: bool = False


class FaultySettled(Model):
    recorded_at: AwareDatetime
    outcome: Literal["returned", "quarantined"]


class HardwareResult(Model):
    receipt: CommandReceipt


class Hardware(Model):
    asset_tag: str
    kind: HardwareKind
    state: Literal["spare", "in_use", "faulty", "on_way"]


class HardwareCase(Model):
    """`here` is false for a case of another place, which only a depot sees."""

    case_id: UUID
    here: bool
    place: str | None
    asset_tag: str
    kind: HardwareKind
    fault_at: datetime
    diagnosis: str
    reported_at: datetime
    acknowledged_at: datetime | None
    replacement_tag: str | None
    courier: str | None
    eta: datetime | None
    sent_at: datetime | None
    closed_at: datetime | None
    settled: Literal["returned", "quarantined"] | None
    late: Literal["acknowledge", "replace"] | None


class SilentTablet(Model):
    device_id: UUID
    last_contact: datetime


class HardwareBoard(Model):
    """Silent tablets had no contact for a day. Call the centre."""

    hardware: tuple[Hardware, ...]
    cases: tuple[HardwareCase, ...]
    silent: tuple[SilentTablet, ...]
