"""Wire contract for incidents and follow-ups, version 1."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from app.sessions.contracts import CommandReceipt, Model, Reason
from app.sessions.lifecycle import State

CONTRACT_VERSION = "1.0.0"

Revision = Annotated[int, Field(strict=True, ge=1, lt=2**31)]
Resolution = Literal["rebooked", "done", "not_needed"]
FollowUpState = Literal["open", "proposed", "rebooked", "done", "not_needed"]


class AffectedSession(Model):
    """Nobody can report an affected session without an owner and a due time."""

    session_id: UUID
    owner_id: UUID
    due_at: AwareDatetime
    action: Reason


class IncidentRequest(Model):
    """`task_id` names the handover task that it came from."""

    opened_at: AwareDatetime
    reason: Reason
    task_id: UUID | None = None
    sessions: Annotated[
        tuple[AffectedSession, ...], Field(min_length=1, max_length=200)
    ]

    @model_validator(mode="after")
    def distinct_sessions(self) -> "IncidentRequest":
        if len({s.session_id for s in self.sessions}) != len(self.sessions):
            raise ValueError("Name each session once")
        return self


class Proposal(Model):
    """A new date. Its session is only known once that roster is imported."""

    service_date: date
    session_id: UUID | None = None


class PlanRequest(Model):
    """The next step. It replaces the last one, which stays in the history."""

    planned_at: AwareDatetime
    previous_revision: Revision
    owner_id: UUID
    due_at: AwareDatetime
    action: Reason
    proposal: Proposal | None = None


class ResolveRequest(Model):
    """Only the care team. `rebooked` needs the session that replaces the original."""

    resolved_at: AwareDatetime
    previous_revision: Revision
    resolution: Resolution
    reason: Reason
    replacement_session_id: UUID | None = None
    session_state: Annotated[
        State | None,
        Field(
            description="The state of the original session that the person saw. "
            "If it is another one by now, nothing is saved. Without it, a follow-up "
            "ends only if the session was not lost after its last step.",
            # So that a request from before keeps its exact content.
            exclude_if=lambda v: v is None,
        ),
    ] = None


class BookedSession(Model):
    session_id: UUID
    source_booking_id: str
    service_date: date
    shift_code: str
    state: State


class Moved(Model):
    """One agreed change to a later booking. `reason` is what the care team wrote."""

    from_session_id: UUID
    to_session_id: UUID
    incident_id: UUID
    incident_reason: str
    reason: str
    decided_by: UUID
    decided_at: datetime


class BookingHistory(Model):
    """Every booking that this one replaced or was replaced by, the original first.

    One entry alone means that it was never rescheduled.
    """

    bookings: tuple[BookedSession, ...]
    moves: tuple[Moved, ...]


class Step(Model):
    revision: int
    state: FollowUpState
    owner_id: UUID
    due_at: datetime
    action: str
    reason: str | None
    proposed_on: date | None
    replacement: Annotated[
        BookedSession | None, Field(description="The booking that this step named.")
    ] = None
    decided_by: UUID
    decided_at: datetime


class FollowUp(Model):
    """`session` is the original booking. A replacement never takes its place.

    While the state is `proposed`, the replacement is only a suggestion.
    """

    follow_up_id: UUID
    incident_id: UUID
    session: BookedSession
    revision: int
    state: FollowUpState
    owner_id: UUID
    due_at: datetime
    action: str
    reason: str | None
    proposed_on: date | None
    replacement: BookedSession | None
    decided_by: UUID
    decided_at: datetime


class FollowUpWithHistory(FollowUp):
    history: tuple[Step, ...]


class Incident(Model):
    incident_id: UUID
    task_id: UUID | None
    reason: str
    opened_at: datetime
    opened_by: UUID
    follow_ups: tuple[FollowUpWithHistory, ...]


class IncidentResult(Model):
    receipt: CommandReceipt
    incident: Incident


class FollowUpResult(Model):
    receipt: CommandReceipt
    follow_up: FollowUp


class FollowUpList(Model):
    """Unresolved follow-ups, the earliest due first, and lost sessions without one."""

    as_of: datetime
    follow_ups: tuple[FollowUp, ...]
    unassigned: tuple[BookedSession, ...]
    more: bool
