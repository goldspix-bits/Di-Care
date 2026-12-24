"""Put a digest into words, without any storage."""

from collections.abc import Sequence
from datetime import datetime, timedelta

from app.reporting.digest.contracts import (
    Digest,
    Source,
    SourceKind,
    Workload,
)
from app.reporting.summary.pdf import Line
from app.reporting.summary.text import describe, moment

# A source that recorded nothing for two days before the digest needs a look. A
# centre may close for one day, so one quiet day is no alarm.
STALE_AFTER = timedelta(hours=48)
_LABELS: dict[SourceKind, str] = {
    "roster": "Roster",
    "sessions": "Sessions",
    "uses": "Dialyzer uses",
    "readings": "Readings",
    "billing": "Billing comparisons",
}


def judge(
    found: Sequence[tuple[SourceKind, datetime | None]], now: datetime
) -> tuple[Source, ...]:
    return tuple(
        Source(
            kind=kind,
            last_recorded_at=last,
            stale=last is None or now - last > STALE_AFTER,
        )
        for kind, last in found
    )


def _work(load: Workload) -> str:
    return f"{load.open} open, {load.past_due} past due"


def describe_digest(digest: Digest) -> list[Line]:
    content, queue = digest.content, digest.content.queue
    zone = content.summary.timezone
    label = f"Revision {digest.revision}"
    if digest.reason is not None:
        label += f", {digest.reason.replace('_', ' ')}"
    lines = [
        Line(f"Monday digest {content.summary.site_code}", "title"),
        Line(label),
        Line(f"Made: {moment(queue.as_of, zone)}"),
    ]
    late = [s.kind for s in content.sources if s.stale]
    if late:
        lines += [
            Line(f"Out of date: {', '.join(late)}", "heading"),
            Line("Figures that depend on these sources may be incomplete."),
        ]
    lines += [Line(""), Line("Waiting for somebody at that time", "heading")]
    lines += [
        Line(f"Readings missing now: {len(queue.missing_readings)}"),
        Line(f"Machine loops on hold: {len(queue.held_loops)}"),
        Line(f"Handover tasks: {_work(queue.handover_tasks)}"),
        Line(f"Follow-ups: {_work(queue.follow_ups)}"),
        Line(f"Lost sessions without a follow-up: {queue.unassigned_sessions}"),
        Line(f"Stock corrections waiting for a decision: {queue.stock_decisions}"),
        Line(f"Expenses waiting for a decision: {queue.expense_decisions}"),
        Line(""),
        Line("Last record of each source", "heading"),
    ]
    lines += [
        Line(f"{_LABELS[s.kind]}: {moment(s.last_recorded_at, zone)}")
        for s in content.sources
    ]
    lines += [Line(f"Digest SHA-256 {digest.content_hash}"), Line("")]
    return lines + describe(content.summary)
