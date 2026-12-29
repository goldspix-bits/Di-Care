"""Wire contract for shift readiness and handover, version 1."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from app.centre.guard.service import Readiness
from app.sessions.contracts import CommandReceipt, Model, Reason

CONTRACT_VERSION = "1.1.0"

Status = Literal["ready", "short", "unknown"]
TaskKind = Literal["gap", "action", "clinical"]
Gap = Literal[
    "roster_missing",
    "stations_short",
    "kits_short",
    "kits_unknown",
    "staff_short",
    "staff_unknown",
    "release_blocked",
    "release_unknown",
    "readings_missing",
]
Count = Annotated[int, Field(strict=True, ge=0, le=10_000)]


class Resource(Model):
    """`have` is null when nobody knows. Never add the shortages of two resources."""

    status: Status
    need: int | None
    have: int | None
    short: int


class LoopReadiness(Model):
    loop_id: UUID
    version: int
    readiness: Readiness


class MissingReading(Model):
    loop_id: UUID
    kind: str


class Task(Model):
    task_id: UUID
    kind: TaskKind
    reason: str
    subject_ref: UUID | None
    owner_id: UUID
    due_at: datetime
    opened_at: datetime


class ShiftReadiness(Model):
    """The shift now, with the open tasks. `revision` is the last saved check."""

    service_date: date
    shift_code: str
    as_of: datetime
    revision: int
    recipe_id: UUID | None
    bookings: int | None
    stations: Resource
    kits: Resource
    staff: Resource
    loops: tuple[LoopReadiness, ...]
    missing_readings: tuple[MissingReading, ...]
    gaps: tuple[Gap, ...]
    tasks: tuple[Task, ...]
    newer_recipe_id: Annotated[
        UUID | None,
        Field(
            description="The newest revision of the kit, if `recipe_id` is an older one",
            exclude_if=lambda v: v is None,
        ),
    ] = None


class StaffCount(Model):
    """Counted by a person. The product has no staff roster."""

    present: Count
    needed: Count


class TaskRequest(Model):
    """A gap uses its own name as the reason. Only other tasks have a subject."""

    kind: TaskKind
    reason: Reason
    subject_ref: UUID | None = None
    owner_id: UUID
    due_at: AwareDatetime


class CheckRequest(Model):
    """`previous_revision` is the revision that the person saw, or 0."""

    checked_at: AwareDatetime
    previous_revision: Annotated[int, Field(strict=True, ge=0, lt=2**31)]
    recipe_id: UUID | None = None
    staff: StaffCount | None = None
    tasks: Annotated[tuple[TaskRequest, ...], Field(max_length=100)] = ()


class CheckResult(Model):
    receipt: CommandReceipt
    shift: ShiftReadiness


class CloseTaskRequest(Model):
    closed_at: AwareDatetime
    outcome: Reason


class CloseTaskResult(Model):
    receipt: CommandReceipt
    task_id: UUID
