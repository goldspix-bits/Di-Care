"""Draft a text about one weekly report, and let a person approve it."""

import json
from dataclasses import asdict, dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.assist.briefing.contracts import (
    Briefing,
    BriefingDecision,
    BriefingDecisionRequest,
    BriefingFact,
    BriefingRequest,
    BriefingResult,
    BriefingSentence,
    BriefingView,
)
from app.assist.briefing.facts import Fact, NotTrue, Sentence, check, collect
from app.assist.gateway import Reader, Unavailable
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.reporting.digest.contracts import Digest
from app.reporting.digest.service import list_digests, read_digest
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt

_READ = """
    SELECT b.id, b.digest_id, b.model, b.outcome, b.content, b.created_at, d.verdict,
           d.reason, d.actor_id AS decided_by, d.created_at AS decided_at
    FROM public.briefing b
    LEFT JOIN public.briefing_decision d
      ON (d.operator_id, d.site_id, d.entity_key, d.briefing_id)
         = (b.operator_id, b.site_id, b.entity_key, b.id)
"""


@dataclass(frozen=True)
class Done:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: BriefingResult
    created: bool


def _view(row: Any) -> Briefing:
    return Briefing(
        briefing_id=row.id,
        digest_id=row.digest_id,
        model=row.model,
        outcome=row.outcome,
        facts=tuple(
            BriefingFact(fact_id=f.pop("id"), **f)
            for f in (dict(f) for f in row.content["facts"])
        ),
        sentences=tuple(BriefingSentence(**s) for s in row.content["sentences"]),
        drafted_at=row.created_at,
        decision=None
        if row.verdict is None
        else BriefingDecision(
            verdict=row.verdict,
            reason=row.reason,
            decided_by=row.decided_by,
            decided_at=row.decided_at,
        ),
    )


def _find(conn: Connection, briefing_id: UUID) -> Any:
    return conn.execute(text(_READ + " WHERE b.id = :id"), {"id": briefing_id})


def _before(
    access: Access, subject: str, binding: Binding, digest: Digest
) -> Digest | None:
    week = digest.week_start - timedelta(days=7)
    for entry in list_digests(access, subject, binding).digests:
        if entry.week_start == week:
            return read_digest(access, subject, binding, entry.digest_id)
    return None


def draft_briefing(
    access: Access,
    subject: str,
    binding: Binding,
    reader: Reader,
    key: UUID,
    digest_id: UUID,
    request: BriefingRequest,
) -> Done:
    """A draft that says more than its facts is refused and not shown."""
    access.read(subject, binding, "assist.briefing.decide")
    digest = read_digest(access, subject, binding, digest_id)
    scope = binding.scope
    with scoped_transaction(access.engine, scope) as conn:
        known = _find(conn, key).one_or_none() is not None
    facts: tuple[Fact, ...] = ()
    sentences: tuple[Sentence, ...] = ()
    outcome = "unavailable"
    # Outside any transaction, because a service can be slow.
    if not known:
        facts = collect(digest, _before(access, subject, binding, digest))
        try:
            sentences = check(reader.draft([asdict(fact) for fact in facts]), facts)
            outcome = "drafted"
        except NotTrue:
            outcome = "refused"
        except Unavailable:
            pass
        except Exception:
            # An answer of another kind is an outage. The report stands alone.
            outcome = "unavailable"

    def write(conn: Connection) -> None:
        conn.execute(
            text("""INSERT INTO public.briefing (operator_id, site_id, entity_id, id,
                        digest_id, model, outcome, content, actor_id)
                    VALUES (:operator, :site, :entity, :id, :digest, :model, :outcome,
                        CAST(:content AS jsonb), :actor)"""),
            dict(
                operator=scope.operator_id,
                site=scope.site_id,
                entity=scope.entity_id,
                actor=scope.principal_id,
                id=key,
                digest=digest_id,
                model=reader.model,
                outcome=outcome,
                content=json.dumps(
                    {
                        "facts": [asdict(fact) for fact in facts],
                        "sentences": [asdict(sentence) for sentence in sentences],
                    }
                ),
            ),
        )

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "assist.briefing_drafted",
        request.requested_at,
        {"digest_id": str(digest_id)},
        write,
    )
    with scoped_transaction(access.engine, scope) as conn:
        row = _find(conn, receipt.event_id).one()
    return Done(
        BriefingResult(receipt=to_receipt(receipt), briefing=_view(row)), created
    )


def decide_briefing(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    briefing_id: UUID,
    request: BriefingDecisionRequest,
) -> Done:
    access.read(subject, binding, "assist.briefing.decide")
    scope = binding.scope

    def write(conn: Connection) -> None:
        row = _find(conn, briefing_id).one_or_none()
        if row is None:
            raise Refused(404, "not_found")
        if row.outcome != "drafted":
            raise Refused(409, "nothing_drafted", retry="never")
        # Two people who decide at once wait for each other.
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:name, 42))"),
            {"name": str(briefing_id)},
        )
        if _find(conn, briefing_id).one().verdict is not None:
            raise Refused(409, "already_decided", retry="after_refresh")
        conn.execute(
            text("""INSERT INTO public.briefing_decision (operator_id, site_id,
                        entity_id, briefing_id, verdict, reason, actor_id)
                    VALUES (:operator, :site, :entity, :id, :verdict, :reason,
                        :actor)"""),
            dict(
                operator=scope.operator_id,
                site=scope.site_id,
                entity=scope.entity_id,
                actor=scope.principal_id,
                id=briefing_id,
                verdict=request.verdict,
                reason=request.reason,
            ),
        )

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "assist.briefing_decided",
        request.decided_at,
        {"briefing_id": str(briefing_id), **request.model_dump(mode="json")},
        write,
    )
    with scoped_transaction(access.engine, scope) as conn:
        row = _find(conn, briefing_id).one()
    return Done(
        BriefingResult(receipt=to_receipt(receipt), briefing=_view(row)), created
    )


def read_briefing(
    access: Access, subject: str, binding: Binding, digest_id: UUID
) -> BriefingView:
    """Only for a person who got the report itself."""
    read_digest(access, subject, binding, digest_id)
    try:
        access.read(subject, binding, "assist.briefing.decide")
        where = ""
    except PermissionError:
        where = " AND d.verdict = 'approve'"
    with scoped_transaction(access.engine, binding.scope) as conn:
        row = conn.execute(
            text(
                _READ
                + " WHERE b.digest_id = :digest"
                + where
                + " ORDER BY b.created_at DESC, b.id LIMIT 1"
            ),
            {"digest": digest_id},
        ).one_or_none()
    return BriefingView(briefing=None if row is None else _view(row))
