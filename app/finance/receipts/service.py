"""Keep the file of a bill sealed, and show it only to people who see the expense."""

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.finance.receipts.contracts import (
    EvidenceFile,
    EvidenceResult,
    ExpenseDetail,
    ExpenseDetails,
    MediaType,
)
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt

MAX_BYTES = 5 * 1024 * 1024
_FILE = """
    SELECT f.id AS evidence_id, f.media_type, f.size, f.actor_id AS uploaded_by,
           f.created_at AS uploaded_at, (
               SELECT e.id FROM public.evidence_file e
               WHERE (e.operator_id, e.site_id, e.entity_key, e.fingerprint)
                     = (f.operator_id, f.site_id, f.entity_key, f.fingerprint)
                 AND e.created_at < f.created_at
               ORDER BY e.created_at LIMIT 1) AS seen_before
    FROM public.evidence_file f WHERE f.id = :id"""
_DETAILS = text("""
    WITH shown AS MATERIALIZED (
        SELECT e.operator_id, e.site_id, e.entity_key, e.id, e.amount_minor, e.currency
        FROM public.expense e
        ORDER BY e.state <> 'open', e.created_at DESC, e.id LIMIT 200)
    SELECT d.expense_id, d.supplier, d.billed_on, d.asset_ref, d.evidence_id,
           f.media_type AS evidence_type,
           ARRAY(
               SELECT o.expense_id FROM public.expense_detail o
               JOIN public.expense x ON (x.operator_id, x.site_id, x.entity_key, x.id)
                    = (o.operator_id, o.site_id, o.entity_key, o.expense_id)
               LEFT JOIN public.evidence_file g
                 ON (g.operator_id, g.site_id, g.entity_key, g.id)
                    = (o.operator_id, o.site_id, o.entity_key, o.evidence_id)
               WHERE (o.operator_id, o.site_id, o.entity_key)
                     = (d.operator_id, d.site_id, d.entity_key)
                 AND o.expense_id <> d.expense_id AND x.state <> 'rejected'
                 AND (g.fingerprint = f.fingerprint
                     OR lower(o.supplier) = lower(d.supplier)
                     AND (x.amount_minor, x.currency) = (e.amount_minor, e.currency)
                     AND abs(o.billed_on - d.billed_on) <= 10)
               ORDER BY x.created_at DESC, o.expense_id LIMIT 5) AS similar
    FROM shown e
    JOIN public.expense_detail d
      ON (d.operator_id, d.site_id, d.entity_key, d.expense_id)
         = (e.operator_id, e.site_id, e.entity_key, e.id)
    LEFT JOIN LATERAL (
        SELECT * FROM public.evidence_file f
        WHERE (f.operator_id, f.site_id, f.entity_key, f.id)
              = (d.operator_id, d.site_id, d.entity_key, d.evidence_id) LIMIT 1) f ON true
""")


@dataclass(frozen=True)
class Kept:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: EvidenceResult
    created: bool


def media_type(content: bytes) -> MediaType | None:
    """By its first bytes. What the sender calls it does not count."""
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "image/webp"
    return "application/pdf" if content.startswith(b"%PDF-") else None


def keep_file(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    at: datetime,
    content: bytes,
) -> Kept:
    access.read(subject, binding, "finance.expense.request")
    found = media_type(content)
    if found is None:
        raise Refused(422, "unknown_file_type", retry="never")
    scope = binding.scope
    fingerprint = access.patients.mark(
        scope.operator_id, hashlib.sha256(content).hexdigest()
    )

    def write(conn: Connection) -> None:
        conn.execute(
            text("""INSERT INTO public.evidence_file (operator_id, site_id, entity_id, id,
                        fingerprint, media_type, size, body, actor_id)
                    VALUES (:operator, :site, :entity, :event, :fingerprint, :media, :size,
                        :body, :actor)"""),
            dict(
                operator=scope.operator_id,
                site=scope.site_id,
                entity=scope.entity_id,
                actor=scope.principal_id,
                event=key,
                fingerprint=fingerprint,
                media=found,
                size=len(content),
                body=access.patients.seal_file(scope.operator_id, key, content),
            ),
        )

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "finance.evidence_kept",
        at,
        {"fingerprint": fingerprint, "media_type": found, "size": len(content)},
        write,
    )
    with scoped_transaction(access.engine, scope) as conn:
        row = conn.execute(text(_FILE), {"id": receipt.event_id}).mappings().one()
    return Kept(
        EvidenceResult(receipt=to_receipt(receipt), evidence=EvidenceFile(**row)),
        created,
    )


def read_file(
    access: Access, subject: str, binding: Binding, evidence_id: UUID
) -> tuple[str, bytes]:
    access.read(subject, binding, "finance.expense.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        row: Any = conn.execute(
            text("SELECT media_type, body FROM public.evidence_file WHERE id = :id"),
            {"id": evidence_id},
        ).one_or_none()
    if row is None:
        raise Refused(404, "not_found")
    return row.media_type, access.patients.open_file(
        binding.scope.operator_id, evidence_id, bytes(row.body)
    )


def read_details(access: Access, subject: str, binding: Binding) -> ExpenseDetails:
    """For the same expenses that the list of expenses shows."""
    access.read(subject, binding, "finance.expense.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        rows = conn.execute(_DETAILS).mappings().all()
    return ExpenseDetails(details=tuple(ExpenseDetail(**row) for row in rows))
