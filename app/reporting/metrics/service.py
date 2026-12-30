"""Freeze weekly metrics with the sessions behind them.

One statement reads every fact, so a run describes a single moment. Later facts
never change it. Run the week again to include them.
"""

import json
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.events.moment import before_reporting
from app.identity.access import Access, Binding
from app.identity.scope import Scope, scoped_transaction
from app.reporting.metrics.contracts import (
    MetricRun,
    MetricSession,
    MetricSessionPage,
    MetricValue,
    RunRequest,
    RunResult,
    Watermarks,
)
from app.reporting.metrics.rules import (
    DEFINITION_VERSION,
    DELIVERED,
    METRICS,
    Metric,
    Session,
    counted,
    is_unresolved,
    summarise,
)
from app.sessions.lifecycle import Refused, require_time
from app.sessions.service import run_command, to_receipt

MAX_PAGE = 200
# Older runs did not keep their time zone.
ZONE = "coalesce(r.source_watermarks->>'timezone', w.timezone)"


@dataclass(frozen=True)
class Computed:
    result: RunResult
    created: bool


# A session belongs to the week in which care started, on the site's calendar.
# One that never started belongs to the week it was booked for.
_FACTS = text("""
    WITH here AS (
        SELECT s.id, s.state, (r.payload->>'service_date')::date AS booked,
               timezone(w.timezone, e.observed_at)::date AS started,
               ARRAY(SELECT u.capture FROM public.serial_use u
                     WHERE (u.operator_id, u.site_id, u.entity_key, u.session_id)
                           = (s.operator_id, s.site_id, s.entity_key, s.id)
                     ORDER BY u.capture) AS captures
        FROM public.care_session s
        JOIN public.site w ON (w.operator_id, w.id) = (s.operator_id, s.site_id)
        JOIN public.import_row r ON (r.operator_id, r.batch_id, r.line)
             = (s.operator_id, s.batch_id, s.line)
        LEFT JOIN public.session_event e
          ON (e.operator_id, e.site_id, e.entity_key, e.session_id)
             = (s.operator_id, s.site_id, s.entity_key, s.id) AND e.kind = 'started'
    )
    SELECT statement_timestamp() AS cutoff,
           timezone(w.timezone, statement_timestamp())::date AS today,
           -- The run keeps the calendar that it used. A later correction of the time
           -- zone moves no session of it to another day.
           jsonb_build_object(
               'timezone', w.timezone,
               'roster', (SELECT max(received_at) FROM public.import_batch
                          WHERE source <> 'walk_in'),
               'sessions', (SELECT max(created_at) FROM public.session_event
                            WHERE kind <> 'drafted'),
               'uses', (SELECT max(created_at) FROM public.serial_use)) AS sources,
           (SELECT coalesce(json_agg(h ORDER BY h.id), '[]') FROM here h
            WHERE coalesce(h.started, h.booked) BETWEEN :first AND :last
               OR h.booked BETWEEN :first AND :last) AS sessions
    FROM public.site w
""")
_ADD_RUN = text("""
    INSERT INTO public.metric_run
        (operator_id, site_id, entity_id, id, week_start, definition_version, cutoff,
         source_watermarks, unresolved, event_id, actor_id)
    VALUES (:operator, :site, :entity, :run, :week, :version, :cutoff,
            CAST(:sources AS jsonb), :unresolved, :run, :actor)
""")
_ADD_MEMBER = text("""
    INSERT INTO public.metric_member
        (operator_id, site_id, entity_id, run_id, metric_code, session_id, counted,
         captures, actor_id)
    VALUES (:operator, :site, :entity, :run, :metric, :session, :counted, :captures, :actor)
""")
_ADD_VALUE = text("""
    INSERT INTO public.metric_value
        (operator_id, site_id, entity_id, run_id, metric_code, numerator, denominator,
         unknown_reason, actor_id)
    VALUES (:operator, :site, :entity, :run, :metric, :numerator, :denominator,
            :reason, :actor)
""")


def run_week(
    access: Access, subject: str, binding: Binding, key: UUID, request: RunRequest
) -> Computed:
    access.read(subject, binding, "metrics.run")

    def write(conn: Connection) -> None:
        write_run(conn, binding.scope, key, request)

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "metrics.week_computed",
        request.occurred_at,
        {"week_start": request.week_start.isoformat()},
        write,
    )
    with scoped_transaction(access.engine, binding.scope) as conn:
        run = _load(conn, "r.id = :run", run=key)
    assert run is not None
    return Computed(RunResult(receipt=to_receipt(receipt), run=run), created)


def _week_end(first: date) -> date:
    try:
        return first + timedelta(days=6)
    except OverflowError as exc:
        raise Refused(422, "week_not_started", ("week_start",)) from exc


def write_run(conn: Connection, scope: Scope, key: UUID, request: RunRequest) -> None:
    """Inside the command `key`. The caller authorizes."""
    first = request.week_start
    last = _week_end(first)
    before_reporting(conn, scope)
    facts = conn.execute(_FACTS, {"first": first, "last": last}).one()
    require_time(request.occurred_at, facts.cutoff, None)
    if first > facts.today:
        raise Refused(422, "week_not_started", ("week_start",))
    eligible: list[Session] = []
    unresolved = 0
    for row in facts.sessions:
        booked = date.fromisoformat(row["booked"])
        day = date.fromisoformat(row["started"]) if row["started"] else booked
        if not first <= day <= last:
            continue
        if row["state"] in DELIVERED:
            eligible.append(Session(row["id"], tuple(row["captures"])))
        unresolved += is_unresolved(row["state"], booked, facts.today)
    base = dict(
        operator=scope.operator_id,
        site=scope.site_id,
        entity=scope.entity_id,
        actor=scope.principal_id,
        run=key,
    )
    conn.execute(
        _ADD_RUN,
        dict(
            **base,
            week=first,
            version=DEFINITION_VERSION,
            cutoff=facts.cutoff,
            sources=json.dumps(facts.sources),
            unresolved=unresolved,
        ),
    )
    members = [
        dict(
            **base,
            metric=metric,
            session=session.id,
            counted=counted(metric, session.captures),
            captures=list(session.captures),
        )
        for metric in METRICS
        for session in eligible
    ]
    if members:
        conn.execute(_ADD_MEMBER, members)
    conn.execute(
        _ADD_VALUE,
        [
            dict(
                **base,
                metric=value.metric,
                numerator=value.numerator,
                denominator=value.denominator,
                reason=value.unknown_reason,
            )
            for value in summarise(eligible, roster=bool(facts.sessions))
        ],
    )


def _load(conn: Connection, where: str, **params: object) -> MetricRun | None:
    row: Any = conn.execute(
        text(f"""
            SELECT r.*, timezone({ZONE}, r.cutoff)::date AS cutoff_day,
                   (SELECT json_object_agg(v.metric_code, json_build_object(
                        'metric', v.metric_code, 'numerator', v.numerator,
                        'denominator', v.denominator, 'unknown_reason', v.unknown_reason))
                    FROM public.metric_value v
                    WHERE (v.operator_id, v.site_id, v.entity_key, v.run_id)
                          = (r.operator_id, r.site_id, r.entity_key, r.id)) AS found
            FROM public.metric_run r
            JOIN public.site w ON (w.operator_id, w.id) = (r.operator_id, r.site_id)
            WHERE {where} ORDER BY r.cutoff DESC LIMIT 1"""),
        params,
    ).one_or_none()
    if row is None:
        return None
    end = row.week_start + timedelta(days=6)
    sources = {k: v for k, v in row.source_watermarks.items() if k != "timezone"}
    return MetricRun(
        run_id=row.id,
        week_start=row.week_start,
        week_end=end,
        definition_version=row.definition_version,
        cutoff=row.cutoff,
        week_complete=row.cutoff_day > end,
        unresolved_sessions=row.unresolved,
        sources=Watermarks.model_validate_json(json.dumps(sources)),
        values=tuple(MetricValue(**row.found[metric]) for metric in METRICS),
    )


def latest_run(conn: Connection, week_start: date) -> MetricRun | None:
    """The newest run on the caller's scoped transaction. The caller authorizes."""
    return _load(
        conn,
        "r.week_start = :week AND r.definition_version = :version",
        week=week_start,
        version=DEFINITION_VERSION,
    )


def find_run(conn: Connection, run_id: UUID) -> MetricRun | None:
    """One exact run on the caller's scoped transaction. The caller authorizes."""
    return _load(conn, "r.id = :run", run=run_id)


def read_week(
    access: Access, subject: str, binding: Binding, week_start: date
) -> MetricRun:
    access.read(subject, binding, "metrics.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        run = latest_run(conn, week_start)
    if run is None:
        raise Refused(404, "not_computed")
    return run


def read_run(access: Access, subject: str, binding: Binding, run_id: UUID) -> MetricRun:
    access.read(subject, binding, "metrics.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        run = find_run(conn, run_id)
    if run is None:
        raise Refused(404, "not_found")
    return run


def read_sessions(
    access: Access,
    subject: str,
    binding: Binding,
    run_id: UUID,
    metric: Metric,
    only: bool | None = None,
    cursor: UUID | None = None,
    limit: int = 100,
) -> MetricSessionPage:
    """The sessions behind one value. `only` selects counted or uncounted ones."""
    access.read(subject, binding, "metrics.read")
    if not 0 < limit <= MAX_PAGE:
        raise Refused(422, "invalid_limit", ("limit",))
    with scoped_transaction(access.engine, binding.scope) as conn:
        if find_run(conn, run_id) is None:
            raise Refused(404, "not_found")
        rows = conn.execute(
            text(f"""
                SELECT m.session_id, m.counted, m.captures,
                       b.payload->>'source_booking_id' AS source_booking_id,
                       timezone({ZONE}, e.observed_at)::date AS delivered_on
                FROM public.metric_member m
                JOIN public.metric_run r ON (r.operator_id, r.site_id, r.entity_key, r.id)
                     = (m.operator_id, m.site_id, m.entity_key, m.run_id)
                JOIN public.care_session s ON (s.operator_id, s.site_id, s.entity_key, s.id)
                     = (m.operator_id, m.site_id, m.entity_key, m.session_id)
                JOIN public.site w ON (w.operator_id, w.id) = (s.operator_id, s.site_id)
                JOIN public.import_row b ON (b.operator_id, b.batch_id, b.line)
                     = (s.operator_id, s.batch_id, s.line)
                JOIN public.session_event e
                  ON (e.operator_id, e.site_id, e.entity_key, e.session_id)
                     = (s.operator_id, s.site_id, s.entity_key, s.id) AND e.kind = 'started'
                WHERE m.run_id = :run AND m.metric_code = :metric
                  AND (CAST(:only AS boolean) IS NULL OR m.counted = :only)
                  AND (CAST(:after AS uuid) IS NULL OR m.session_id > :after)
                ORDER BY m.session_id LIMIT :limit"""),
            dict(run=run_id, metric=metric, only=only, after=cursor, limit=limit + 1),
        ).all()
    page = rows[:limit]
    return MetricSessionPage(
        sessions=tuple(
            MetricSession(
                session_id=row.session_id,
                source_booking_id=row.source_booking_id,
                delivered_on=row.delivered_on,
                captures=tuple(row.captures),
                counted=row.counted,
            )
            for row in page
        ),
        next_cursor=page[-1].session_id if len(rows) > limit else None,
    )
