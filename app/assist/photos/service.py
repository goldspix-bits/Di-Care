"""Ask for a proposal, keep it, and keep what a person made of it."""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from time import monotonic
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, text

from app.assist.gateway import (
    FIELDS,
    SCHEMA_VERSION,
    Kind,
    Proposed,
    Reader,
    Unavailable,
    Unreadable,
    propose,
)
from app.assist.photos.contracts import (
    ConfirmedField,
    PhotoList,
    PhotoReading,
    PhotoResult,
    PhotoReview,
    PhotoReviewRequest,
    ProposedField,
)
from app.finance.receipts.service import media_type, read_file
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt

Origin = Literal["page", "bot", "evidence"]
Route = Literal["off", "stand_in"]
# Who may ask for which kind. A bill belongs to finance, the rest to the floor.
ACTIONS: dict[Kind, str] = {
    "label": "assist.photo.read",
    "meter": "assist.photo.read",
    "receipt": "finance.expense.request",
    "stock_count": "stock.count",
    "supplier_document": "stock.receive",
}
_READ = """
    SELECT p.id, p.kind, p.origin, p.model, p.schema_version, p.outcome, p.fields,
           p.created_at, r.decision, r.fields AS confirmed, r.session_id,
           r.actor_id AS reviewed_by, r.created_at AS reviewed_at
    FROM public.extraction p
    LEFT JOIN public.extraction_review r
      ON (r.operator_id, r.site_id, r.entity_key, r.extraction_id)
         = (p.operator_id, p.site_id, p.entity_key, p.id)
"""


@dataclass(frozen=True)
class Done:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: PhotoResult
    created: bool


def _photo(row: Any) -> PhotoReading:
    names = FIELDS[row.kind]
    review = None
    if row.decision is not None:
        review = PhotoReview(
            decision=row.decision,
            fields=tuple(
                ConfirmedField(
                    name=name,
                    value=row.confirmed.get(name),
                    changed=row.confirmed.get(name)
                    != row.fields.get(name, {}).get("value"),
                )
                for name in names
                if row.decision != "rejected"
            ),
            session_id=row.session_id,
            reviewed_by=row.reviewed_by,
            reviewed_at=row.reviewed_at,
        )
    return PhotoReading(
        photo_id=row.id,
        kind=row.kind,
        origin=row.origin,
        model=row.model,
        schema_version=row.schema_version,
        outcome=row.outcome,
        fields=tuple(
            ProposedField(name=name, **row.fields[name])
            for name in names
            if name in row.fields
        ),
        read_at=row.created_at,
        review=review,
    )


def _find(conn: Connection, photo_id: UUID) -> Any:
    return conn.execute(text(_READ + " WHERE p.id = :id"), {"id": photo_id})


def read_photo(
    access: Access,
    subject: str,
    binding: Binding,
    reader: Reader,
    key: UUID,
    at: datetime,
    kind: Kind,
    content: bytes,
    origin: Origin = "page",
    source_id: UUID | None = None,
) -> Done:
    """The picture is not kept. A retry never asks the service a second time."""
    access.read(subject, binding, ACTIONS[kind])
    if media_type(content) is None:
        raise Refused(422, "unknown_file_type", retry="never")
    scope = binding.scope
    fingerprint = access.patients.mark(
        scope.operator_id, hashlib.sha256(content).hexdigest()
    )
    with scoped_transaction(access.engine, scope) as conn:
        known = _find(conn, key).one_or_none() is not None
    found: dict[str, Proposed] = {}
    outcome, took = "unavailable", 0
    # Outside any transaction, because a service can be slow.
    if not known:
        started = monotonic()
        try:
            found = propose(reader, kind, content)
            outcome = "proposed"
        except Unreadable:
            outcome = "unreadable"
        except Unavailable:
            pass
        took = int((monotonic() - started) * 1000)

    def write(conn: Connection) -> None:
        conn.execute(
            text("""INSERT INTO public.extraction (operator_id, site_id, entity_id, id,
                        kind, origin, source_id, fingerprint, schema_version, model,
                        outcome, fields, took_ms, actor_id)
                    VALUES (:operator, :site, :entity, :id, :kind, :origin, :source,
                        :fingerprint, :version, :model, :outcome,
                        CAST(:fields AS jsonb), :took, :actor)"""),
            dict(
                operator=scope.operator_id,
                site=scope.site_id,
                entity=scope.entity_id,
                actor=scope.principal_id,
                id=key,
                kind=kind,
                origin=origin,
                source=source_id,
                fingerprint=fingerprint,
                version=SCHEMA_VERSION,
                model=reader.model,
                outcome=outcome,
                fields=json.dumps(
                    {
                        name: {"value": p.value, "confidence": p.confidence}
                        for name, p in found.items()
                    }
                ),
                took=took,
            ),
        )

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "assist.photo_read",
        at,
        {
            "kind": kind,
            "origin": origin,
            "source_id": str(source_id) if source_id else None,
            "fingerprint": fingerprint,
        },
        write,
    )
    with scoped_transaction(access.engine, scope) as conn:
        row = _find(conn, receipt.event_id).one()
    return Done(PhotoResult(receipt=to_receipt(receipt), photo=_photo(row)), created)


def read_evidence(
    access: Access,
    subject: str,
    binding: Binding,
    reader: Reader,
    key: UUID,
    at: datetime,
    evidence_id: UUID,
) -> Done:
    """Read the kept photo of a bill."""
    _, content = read_file(access, subject, binding, evidence_id)
    return read_photo(
        access,
        subject,
        binding,
        reader,
        key,
        at,
        "receipt",
        content,
        "evidence",
        evidence_id,
    )


def review_photo(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    photo_id: UUID,
    request: PhotoReviewRequest,
) -> Done:
    """Once for each photo. This confirms what stands there and records no fact."""
    scope = binding.scope
    with scoped_transaction(access.engine, scope) as conn:
        row = _find(conn, photo_id).one_or_none()
    if row is None:
        access.read(subject, binding, "site.read")
        raise Refused(404, "not_found")
    access.read(subject, binding, ACTIONS[row.kind])
    names = FIELDS[row.kind]
    rejected = request.decision == "rejected"
    if set(request.fields) != (set() if rejected else set(names)):
        raise Refused(422, "confirm_each_field", ("fields",))
    if request.session_id and (rejected or row.kind != "label"):
        raise Refused(422, "no_session_for_this", ("session_id",))
    if row.outcome != "proposed" and not rejected:
        # Without a proposal there is nothing to confirm. Enter it by hand.
        raise Refused(409, "nothing_proposed", retry="never")
    edits = sum(
        value != row.fields[name]["value"] for name, value in request.fields.items()
    )

    def write(conn: Connection) -> None:
        # Two people who decide at once wait for each other.
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:name, 43))"),
            {"name": str(photo_id)},
        )
        if conn.scalar(
            text("SELECT true FROM public.extraction_review WHERE extraction_id = :id"),
            {"id": photo_id},
        ):
            raise Refused(409, "already_decided", retry="after_refresh")
        if request.session_id and not conn.scalar(
            text("SELECT true FROM public.care_session WHERE id = :id"),
            {"id": request.session_id},
        ):
            raise Refused(422, "unknown_session", ("session_id",))
        conn.execute(
            text("""INSERT INTO public.extraction_review (operator_id, site_id,
                        entity_id, extraction_id, decision, fields, edits, session_id,
                        actor_id)
                    VALUES (:operator, :site, :entity, :id, :decision,
                        CAST(:fields AS jsonb), :edits, :session, :actor)"""),
            dict(
                operator=scope.operator_id,
                site=scope.site_id,
                entity=scope.entity_id,
                actor=scope.principal_id,
                id=photo_id,
                decision="rejected"
                if rejected
                else "corrected"
                if edits
                else "accepted",
                fields=json.dumps(request.fields),
                edits=edits,
                session=request.session_id,
            ),
        )

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "assist.photo_reviewed",
        request.reviewed_at,
        {"photo_id": str(photo_id), **request.model_dump(mode="json")},
        write,
    )
    with scoped_transaction(access.engine, scope) as conn:
        row = _find(conn, photo_id).one()
    return Done(PhotoResult(receipt=to_receipt(receipt), photo=_photo(row)), created)


def list_photos(
    access: Access, subject: str, binding: Binding, route: Route
) -> PhotoList:
    """The caller's own photos of the last day, and those from the caller's phone."""
    access.read(subject, binding, "assist.photo.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        rows = conn.execute(
            text(
                _READ
                + """ LEFT JOIN public.bot_message m
                       ON (m.operator_id, m.site_id, m.entity_key, m.id)
                          = (p.operator_id, p.site_id, p.entity_key, p.source_id)
                      LEFT JOIN public.bot_phone b
                       ON (b.operator_id, b.site_id, b.entity_key, b.id)
                          = (m.operator_id, m.site_id, m.entity_key, m.phone_id)
                      WHERE p.kind IN ('label', 'meter')
                        AND p.created_at > clock_timestamp() - interval '1 day'
                        AND coalesce(b.person_id, p.actor_id) = :me
                      ORDER BY p.created_at DESC LIMIT 50"""
            ),
            {"me": binding.scope.principal_id},
        ).all()
    return PhotoList(route=route, photos=tuple(_photo(row) for row in rows))
