"""Wire contract for the weekly digest, version 1."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from app.centre.handover.contracts import MissingReading
from app.reporting.metrics.contracts import MetricValue
from app.reporting.metrics.rules import Metric
from app.reporting.summary.contracts import Summary
from app.sessions.contracts import CommandReceipt, Model, Reason

CONTRACT_VERSION = "1.1.0"

SourceKind = Literal["roster", "sessions", "uses", "readings", "billing"]
Freshness = Literal["fresh", "stale"]


class Source(Model):
    """`last_recorded_at` is null if the source never recorded anything here."""

    kind: SourceKind
    last_recorded_at: datetime | None
    stale: bool


class Workload(Model):
    open: int
    past_due: int


class Queue(Model):
    """What waited for somebody when the digest was made, from any week."""

    as_of: datetime
    missing_readings: tuple[MissingReading, ...]
    held_loops: tuple[UUID, ...]
    handover_tasks: Workload
    follow_ups: Workload
    unassigned_sessions: int
    stock_decisions: int
    expense_decisions: int


class DigestContent(Model):
    """Frozen. `freshness` is stale if any source is."""

    summary: Summary
    queue: Queue
    sources: tuple[Source, ...]
    freshness: Freshness


class DigestEntry(Model):
    """`superseded` means that a later revision of the same week exists."""

    digest_id: UUID
    week_start: date
    revision: int
    reason: str | None
    created_at: datetime
    freshness: Freshness
    superseded: bool


class Digest(DigestEntry):
    """`content_hash` is the SHA-256 of the content. The PDF prints the same value."""

    content_hash: str
    content: DigestContent


class DigestList(Model):
    digests: tuple[DigestEntry, ...]


class RevisionRequest(Model):
    """`previous_revision` is the last one that the person saw, or 0."""

    requested_at: AwareDatetime
    previous_revision: Annotated[int, Field(strict=True, ge=0, lt=2**31)]
    reason: Reason


class DigestResult(Model):
    receipt: CommandReceipt
    digest: Digest


class CentreWeek(Model):
    """The latest digest that the caller got from one centre. Null means none."""

    site_id: UUID
    entity_id: UUID | None
    site_code: str
    digest_id: UUID | None
    revision: int | None
    freshness: Freshness | None
    definition_version: int | None
    values: tuple[MetricValue, ...]
    queue: Queue | None
    superseded: bool = Field(
        default=False,
        description="A later revision exists that the caller did not get. The figures"
        " of this one are out of date, so they are empty.",
    )


class PooledValue(Model):
    """Sums over `centres`. Null counts mean that no centre had a figure.

    `left_out` centres had no digest, no figure, or one with another definition.
    """

    metric: Metric
    numerator: int | None
    denominator: int | None
    centres: int
    left_out: int


class Waiting(Model):
    """Sums over the centres that have a digest, each as of its own `as_of`."""

    missing_readings: int
    held_loops: int
    handover_tasks: Workload
    follow_ups: Workload
    unassigned_sessions: int
    stock_decisions: int
    expense_decisions: int


class Rollup(Model):
    """`complete` means that no centre was left out of any figure."""

    week_start: date
    definition_version: int | None
    complete: bool
    freshness: Freshness | None
    values: tuple[PooledValue, ...]
    waiting: Waiting | None
    centres: tuple[CentreWeek, ...]
