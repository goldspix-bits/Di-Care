"""Wire contract for weekly metric runs, version 1."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, field_validator

from app.reporting.metrics.rules import Metric, Unknown
from app.sessions.contracts import CommandReceipt, Model

CONTRACT_VERSION = "1.0.0"


class RunRequest(Model):
    occurred_at: AwareDatetime
    week_start: date

    @field_validator("week_start")
    @classmethod
    def starts_on_monday(cls, value: date) -> date:
        if value.weekday():
            raise ValueError("A week starts on Monday")
        return value


class MetricValue(Model):
    """Null counts are unknown. A zero denominator has no percentage."""

    metric: Metric
    numerator: int | None
    denominator: int | None
    unknown_reason: Unknown | None


class Watermarks(Model):
    """When each source last recorded anything here. Null means never."""

    roster: datetime | None
    sessions: datetime | None
    uses: datetime | None


class MetricRun(Model):
    """One frozen result. `week_complete` is false if the week was not over."""

    run_id: UUID
    week_start: date
    week_end: date
    definition_version: int
    cutoff: datetime
    week_complete: bool
    unresolved_sessions: int
    sources: Watermarks
    values: tuple[MetricValue, ...]


class RunResult(Model):
    receipt: CommandReceipt
    run: MetricRun


class MetricSession(Model):
    """Facts as they were at the cutoff of the run."""

    session_id: UUID
    source_booking_id: str
    delivered_on: date
    captures: tuple[Literal["barcode", "manual"], ...]
    counted: bool


class MetricSessionPage(Model):
    sessions: tuple[MetricSession, ...]
    next_cursor: UUID | None
