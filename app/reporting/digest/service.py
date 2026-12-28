"""Freeze one week with what still waits, and give it to each manager once."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.centre.handover.contracts import MissingReading
from app.centre.handover.service import MISSING
from app.followup.service import COUNT_UNASSIGNED
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.jobs.service import LostLease, finish_job, take_job
from app.reporting.digest.contracts import (
    CentreWeek,
    Digest,
    DigestContent,
    DigestEntry,
    DigestList,
    DigestResult,
    Queue,
    RevisionRequest,
    Rollup,
    SourceKind,
    Workload,
)
from app.reporting.digest.rollup import pool
from app.reporting.digest.text import describe_digest, judge
from app.reporting.metrics.contracts import RunRequest
from app.reporting.metrics.service import write_run
from app.reporting.summary.pdf import render
from app.reporting.summary.service import load_summary
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt

MAKE = "digest.make"
_CALENDAR = text("""
    SELECT clock_timestamp() AS now, timezone(timezone, clock_timestamp())::date AS today
    FROM public.site
""")
# One statement, so that no patient is missing between two of these figures.
_QUEUE = text(f"""
    WITH follow AS (
        SELECT DISTINCT ON (link_id) state, due_at FROM public.follow_up
        ORDER BY link_id, revision DESC)
    SELECT statement_timestamp() AS now, ({COUNT_UNASSIGNED}) AS unassigned,
           (SELECT count(*) FROM follow WHERE state IN ('open', 'proposed')) AS follow,
           (SELECT count(*) FROM follow WHERE state IN ('open', 'proposed')
              AND due_at < statement_timestamp()) AS late_follow,
           ARRAY(SELECT DISTINCT h.loop_id FROM public.loop_hold h
                 WHERE h.release_event_id IS NULL ORDER BY 1) AS held,
           (SELECT count(*) FROM public.handover_task
            WHERE closed_event_id IS NULL) AS tasks,
           (SELECT count(*) FROM public.handover_task
            WHERE closed_event_id IS NULL
              AND due_at < statement_timestamp()) AS late_tasks,
           (SELECT count(*) FROM public.adjustment WHERE state = 'open') AS adjustments,
           (SELECT count(*) FROM public.expense WHERE state = 'open') AS expenses,
           -- In the same moment as the holds, or a check could be in neither.
           (SELECT coalesce(jsonb_agg(jsonb_build_object(
                'loop_id', m.loop_id, 'kind', m.kind)), '[]')
            FROM ({MISSING}) m) AS missing,
           (SELECT max(received_at) FROM public.asset_reading) AS readings,
           (SELECT max(created_at) FROM public.comparison_case) AS billing
""")
_ADD = text("""
    INSERT INTO public.digest_revision
        (operator_id, site_id, entity_id, id, week_start, revision, reason, content,
         content_hash, freshness, actor_id)
    VALUES (:operator, :site, :entity, :digest, :week, :revision, :reason, :content,
            :hash, :freshness, :actor)
""")
_ADD_SOURCE = text("""
    INSERT INTO public.digest_source
        (operator_id, site_id, entity_id, digest_id, kind, last_recorded_at, stale)
    VALUES (:operator, :site, :entity, :digest, :kind, :last, :stale)
""")
_DELIVER = text("""
    INSERT INTO public.digest_delivery
        (operator_id, site_id, entity_id, digest_id, recipient_id, actor_id)
    SELECT :operator, :site, CAST(:entity AS uuid), :digest, person, :actor
    FROM public.digest_recipients() person
""")
_READ = """
    SELECT d.id AS digest_id, d.week_start, d.revision, d.reason, d.created_at,
           d.freshness, d.content, d.content_hash,
           -- The reader may not see the newer one itself.
           public.digest_superseded(d.week_start, d.revision) AS superseded
    FROM public.digest_revision d
"""
# The policy of this table shows a person only their own rows.
_MINE = """
    JOIN public.digest_delivery i
      ON (i.operator_id, i.site_id, i.entity_key, i.digest_id)
         = (d.operator_id, d.site_id, d.entity_key, d.id)
"""


@dataclass(frozen=True)
class Revised:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: DigestResult
    created: bool


def _collect(conn: Connection, run_id: UUID) -> DigestContent:
    summary = load_summary(conn, run_id)
    assert summary is not None
    loops = conn.scalars(text("SELECT DISTINCT loop_id FROM public.centre_station"))
    row = conn.execute(_QUEUE, {"loops": sorted(loops)}).one()
    now: datetime = row.now
    seen = summary.run.sources
    found: list[tuple[SourceKind, datetime | None]] = [
        ("roster", seen.roster),
        ("sessions", seen.sessions),
        ("uses", seen.uses),
        ("readings", row.readings),
        ("billing", row.billing),
    ]
    sources = judge(found, now)
    return DigestContent(
        summary=summary,
        queue=Queue(
            as_of=now,
            missing_readings=tuple(MissingReading(**one) for one in row.missing),
            held_loops=tuple(row.held),
            handover_tasks=Workload(open=row.tasks, past_due=row.late_tasks),
            follow_ups=Workload(open=row.follow, past_due=row.late_follow),
            unassigned_sessions=row.unassigned,
            stock_decisions=row.adjustments,
            expense_decisions=row.expenses,
        ),
        sources=sources,
        freshness="stale" if any(s.stale for s in sources) else "fresh",
    )


def _make(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    week: date,
    at: datetime,
    previous: int,
    reason: str | None,
) -> tuple[Any, bool]:
    """The run, the digest and its deliveries are one transaction, or nothing."""
    access.read(subject, binding, MAKE)
    scope = binding.scope

    def write(conn: Connection) -> None:
        if (conn.execute(_CALENDAR).one().today - week).days < 7:
            raise Refused(422, "week_not_over", ("week_start",))
        write_run(conn, scope, key, RunRequest(occurred_at=at, week_start=week))
        content = _collect(conn, key)
        body = content.model_dump_json()
        base = dict(
            operator=scope.operator_id,
            site=scope.site_id,
            entity=scope.entity_id,
            actor=scope.principal_id,
            digest=key,
        )
        try:
            conn.execute(
                _ADD,
                dict(
                    **base,
                    week=week,
                    revision=previous + 1,
                    reason=reason,
                    content=body,
                    hash=sha256(body.encode()).hexdigest(),
                    freshness=content.freshness,
                ),
            )
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) == "DC070":
                raise Refused(409, "stale_revision", retry="after_refresh") from exc
            raise
        for source in content.sources:
            conn.execute(
                _ADD_SOURCE,
                dict(
                    **base,
                    kind=source.kind,
                    last=source.last_recorded_at,
                    stale=source.stale,
                ),
            )
        conn.execute(_DELIVER, base)

    return run_command(
        access,
        subject,
        binding,
        key,
        "digest.made",
        at,
        {
            "week_start": week.isoformat(),
            "previous_revision": previous,
            "reason": reason,
        },
        write,
    )


def run_monday(
    access: Access, subject: str, binding: Binding, seconds: int = 120
) -> UUID | None:
    """Make the digest of the last complete week, unless it exists.

    A worker calls this as often as it likes. None means that there was nothing to
    do, or that another worker is doing it.
    """
    access.read(subject, binding, MAKE)
    with scoped_transaction(access.engine, binding.scope) as conn:
        clock = conn.execute(_CALENDAR).one()
    now: datetime = clock.now
    today: date = clock.today
    week = today - timedelta(days=today.weekday() + 7)
    lease = take_job(access, subject, binding, f"digest:{week}", seconds)
    if lease is None:
        return None
    key: UUID | None = uuid4()
    assert key is not None
    try:
        _make(access, subject, binding, key, week, now, 0, None)
    except Refused as error:
        if error.code != "stale_revision":
            raise
        # An earlier worker saved it and stopped before it could say so.
        key = None
    try:
        finish_job(access, subject, binding, lease, lambda conn: None)
    except LostLease:
        # The digest is saved once in any case. Another worker ends the job.
        pass
    return key


def revise_digest(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    week_start: date,
    request: RevisionRequest,
) -> Revised:
    """Make a week again, with the facts of now. The old revision stays."""
    if week_start.weekday():
        raise Refused(422, "invalid_week", ("week_start",))
    receipt, created = _make(
        access,
        subject,
        binding,
        key,
        week_start,
        request.requested_at,
        request.previous_revision,
        request.reason,
    )
    with scoped_transaction(access.engine, binding.scope) as conn:
        row = conn.execute(text(_READ + " WHERE d.id = :id"), {"id": key}).one()
    result = DigestResult(receipt=to_receipt(receipt), digest=_digest(row))
    return Revised(result, created)


def _digest(row: Any) -> Digest:
    facts = dict(row._mapping)
    content = DigestContent.model_validate_json(facts.pop("content"))
    return Digest(**facts, content=content)


def list_digests(access: Access, subject: str, binding: Binding) -> DigestList:
    """The caller's inbox here, the newest first."""
    access.read(subject, binding, "digest.read")
    query = _READ + _MINE + " ORDER BY d.week_start DESC, d.revision DESC LIMIT 100"
    with scoped_transaction(access.engine, binding.scope) as conn:
        rows = conn.execute(text(query)).all()
    names = DigestEntry.model_fields
    return DigestList(
        digests=tuple(
            DigestEntry(**{n: getattr(row, n) for n in names}) for row in rows
        )
    )


def read_digest(
    access: Access, subject: str, binding: Binding, digest_id: UUID
) -> Digest:
    """Only for a person who got it and still has the role."""
    access.read(subject, binding, "digest.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        row = conn.execute(
            text(_READ + _MINE + " WHERE d.id = :id"), {"id": digest_id}
        ).one_or_none()
    if row is None:
        raise Refused(404, "not_found")
    return _digest(row)


def _centre(
    access: Access, subject: str, binding: Binding, week_start: date
) -> CentreWeek:
    code = access.read(subject, binding, "digest.read")
    query = (
        _READ + _MINE + " WHERE d.week_start = :week ORDER BY d.revision DESC LIMIT 1"
    )
    with scoped_transaction(access.engine, binding.scope) as conn:
        row = conn.execute(text(query), {"week": week_start}).one_or_none()
    digest = None if row is None else _digest(row)
    if digest is not None and digest.superseded:
        # Known to be corrected, by figures that this person was not given.
        return CentreWeek(
            site_id=binding.scope.site_id,
            entity_id=binding.scope.entity_id,
            site_code=code,
            digest_id=digest.digest_id,
            revision=digest.revision,
            freshness=None,
            definition_version=None,
            values=(),
            queue=None,
            superseded=True,
        )
    run = digest.content.summary.run if digest else None
    return CentreWeek(
        site_id=binding.scope.site_id,
        entity_id=binding.scope.entity_id,
        site_code=code,
        digest_id=digest.digest_id if digest else None,
        revision=digest.revision if digest else None,
        freshness=digest.freshness if digest else None,
        definition_version=run.definition_version if run else None,
        values=run.values if run else (),
        queue=digest.content.queue if digest else None,
    )


def read_rollup(
    access: Access, subject: str, binding: Binding, week_start: date
) -> Rollup:
    """One week over every centre of this operator where the caller reads digests now.

    Each centre is read under its own assignment. One that refuses is not mentioned.
    If the access service gives no answer, the whole request fails.
    """
    access.read(subject, binding, "digest.read")
    if week_start.weekday():
        raise Refused(422, "invalid_week", ("week_start",))
    found: dict[tuple[str, str], CentreWeek] = {}
    for other in access.held(subject):
        scope = other.scope
        if scope.operator_id != binding.scope.operator_id:
            continue
        try:
            centre = _centre(access, subject, other, week_start)
        except PermissionError:
            continue
        # Two assignments at one place are still one centre.
        found[centre.site_code, str(scope.entity_id)] = centre
    return pool(week_start, [found[key] for key in sorted(found)])


def to_pdf(digest: Digest, synthetic: bool = False) -> bytes:
    site = digest.content.summary.site_code
    title = f"Monday digest {site}, week of {digest.week_start}"
    return render(title, describe_digest(digest), synthetic)
