"""Pool one week over several centres, without any storage."""

from collections.abc import Sequence
from datetime import date

from app.reporting.digest.contracts import (
    CentreWeek,
    PooledValue,
    Queue,
    Rollup,
    Waiting,
    Workload,
)
from app.reporting.metrics.rules import METRICS, Metric


def _pool(
    metric: Metric, version: int | None, centres: Sequence[CentreWeek]
) -> PooledValue:
    """Add numerators and denominators. A mean of rates would favour small centres."""
    known = [
        (value.numerator, value.denominator)
        for centre in centres
        if centre.definition_version == version
        for value in centre.values
        if value.metric == metric
        and value.numerator is not None
        and value.denominator is not None
    ]
    return PooledValue(
        metric=metric,
        numerator=sum(n for n, _ in known) if known else None,
        denominator=sum(d for _, d in known) if known else None,
        centres=len(known),
        left_out=len(centres) - len(known),
    )


def _add(loads: Sequence[Workload]) -> Workload:
    return Workload(
        open=sum(load.open for load in loads),
        past_due=sum(load.past_due for load in loads),
    )


def _wait(queues: Sequence[Queue]) -> Waiting | None:
    if not queues:
        return None
    return Waiting(
        missing_readings=sum(len(q.missing_readings) for q in queues),
        held_loops=sum(len(q.held_loops) for q in queues),
        handover_tasks=_add([q.handover_tasks for q in queues]),
        follow_ups=_add([q.follow_ups for q in queues]),
        unassigned_sessions=sum(q.unassigned_sessions for q in queues),
        stock_decisions=sum(q.stock_decisions for q in queues),
        expense_decisions=sum(q.expense_decisions for q in queues),
    )


def pool(week_start: date, centres: Sequence[CentreWeek]) -> Rollup:
    versions = [
        c.definition_version for c in centres if c.definition_version is not None
    ]
    version = max(versions, default=None)
    values = tuple(_pool(metric, version, centres) for metric in METRICS)
    seen = {c.freshness for c in centres if c.freshness is not None}
    return Rollup(
        week_start=week_start,
        definition_version=version,
        complete=all(value.left_out == 0 for value in values),
        freshness="stale" if "stale" in seen else "fresh" if seen else None,
        values=values,
        waiting=_wait([c.queue for c in centres if c.queue is not None]),
        centres=tuple(centres),
    )
