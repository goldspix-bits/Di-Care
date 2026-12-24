"""Wire contract for treatments that were written on paper, version 1."""

from datetime import date, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, StringConstraints, model_validator

from app.sessions.contracts import CommandReceipt, Model, Reason, SessionView

CONTRACT_VERSION = "1.0.0"

PaperRef = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_upper=True,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9/_.-]{0,63}$",
    ),
]


class PaperRequest(Model):
    """The whole treatment, after its end. It never opens a session."""

    paper_ref: PaperRef
    station_id: UUID
    started_at: AwareDatetime
    ended_at: AwareDatetime
    outcome: Literal["completed", "shortened"]
    reason: Reason | None = None

    @model_validator(mode="after")
    def check_the_course(self) -> Self:
        if self.outcome == "shortened" and self.reason is None:
            raise ValueError("A shortened session needs a reason")
        if self.started_at >= self.ended_at:
            raise ValueError("A treatment ends after its start")
        return self


class PaperResult(Model):
    receipt: CommandReceipt
    session: SessionView


class ReviewRequest(Model):
    """Compare the entry with the sheet and with the water log on paper."""

    reviewed_at: AwareDatetime
    verdict: Literal["confirmed", "disputed"]
    reason: Reason


class ReviewResult(Model):
    receipt: CommandReceipt


class PaperEntry(Model):
    session_id: UUID
    source_booking_id: str
    service_date: date
    shift_code: str
    paper_ref: str
    station_id: UUID
    started_at: datetime
    ended_at: datetime
    state: str
    entered_at: datetime
    entered_by: UUID
    verdict: Literal["confirmed", "disputed"] | None
    reason: str | None


class PaperList(Model):
    """Everything that nobody compared or that is disputed, then the last 30 days.
    At most 200, the oldest open one first."""

    entries: tuple[PaperEntry, ...]
