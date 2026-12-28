"""Accept a use that already happened, or keep it as evidence for a review.

A device that was offline reports what it saw. If the unit moved on meanwhile,
the report is not wrong, so it is never thrown away. The database holds the unit
and groups the claims. No stock moves for a contested claim.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.sessions.lifecycle import Refused
from app.sessions.service import load_session, run_command, to_receipt
from app.stock.conflicts.contracts import Claim, ClaimResult, Dispute, DisputeList
from app.stock.issue.contracts import UseRequest
from app.stock.issue.ledger import lock_serial
from app.stock.issue.service import apply_use, load_use

# These say that two records compete. Any other refusal means that the report
# itself is incomplete or impossible.
CONTESTED = frozenset(
    {
        "release_missing",
        "reuse_not_approved",
        "serial_changed",
        "serial_in_use",
        "serial_unavailable",
        "session_not_delivered",
        "use_already_recorded",
        "uses_exhausted",
        "wrong_patient",
    }
)
_ADD = text("""
    INSERT INTO public.serial_claim
        (operator_id, site_id, entity_id, event_id, serial_id, session_id, patient_ref,
         expected_version, decision, reason, actor_id)
    SELECT operator_id, site_id, entity_id, :event, :serial, id, patient_ref,
           :version, 'contested', :reason, :actor
    FROM public.care_session WHERE id = :session
""")
_CLAIM = text("""
    SELECT c.decision, c.reason, d.id AS dispute_id
    FROM public.serial_claim c
    LEFT JOIN public.dispute_member m
      ON (m.operator_id, m.site_id, m.entity_key, m.claim_id)
         = (c.operator_id, c.site_id, c.entity_key, c.event_id)
     AND c.decision = 'contested'
    LEFT JOIN public.dispute d
      ON (d.operator_id, d.site_id, d.entity_key, d.id)
         = (m.operator_id, m.site_id, m.entity_key, m.dispute_id)
    WHERE c.event_id = :event
""")
_DISPUTES = text("""
    SELECT d.id AS dispute_id, d.serial_id, s.serial, d.expected_version,
           s.state = 'DISCARDED' AS discarded,
           d.created_at AS opened_at, c.event_id AS claim_id, c.session_id,
           u.serial AS claimed_serial, c.expected_version AS claimed_version,
           c.patient_ref AS patient_id, c.decision, c.reason, o.occurred_at,
           o.received_at, c.actor_id AS recorded_by
    FROM public.dispute d
    JOIN public.serial_unit s
      ON (s.operator_id, s.site_id, s.entity_key, s.id)
         = (d.operator_id, d.site_id, d.entity_key, d.serial_id)
    JOIN public.dispute_member m
      ON (m.operator_id, m.site_id, m.entity_key, m.dispute_id)
         = (d.operator_id, d.site_id, d.entity_key, d.id)
    JOIN public.serial_claim c
      ON (c.operator_id, c.site_id, c.entity_key, c.event_id)
         = (m.operator_id, m.site_id, m.entity_key, m.claim_id)
    JOIN public.serial_unit u
      ON (u.operator_id, u.site_id, u.entity_key, u.id)
         = (c.operator_id, c.site_id, c.entity_key, c.serial_id)
    JOIN public.observation o
      ON (o.operator_id, o.event_id) = (c.operator_id, c.event_id)
    WHERE d.state = 'open'
    ORDER BY d.created_at, d.id, o.received_at, c.event_id
""")
_HEADER = (
    "dispute_id",
    "serial_id",
    "serial",
    "expected_version",
    "opened_at",
    "discarded",
)


@dataclass(frozen=True)
class Claimed:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: ClaimResult
    created: bool


def claim_content(session_id: UUID, request: UseRequest) -> dict[str, Any]:
    return {
        "session_id": str(session_id),
        **request.model_dump(mode="json", exclude={"occurred_at"}),
    }


def submit_claim(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    session_id: UUID,
    request: UseRequest,
    before: Callable[[Connection], None] | None = None,
) -> Claimed:
    """`before` runs first in the transaction, and only if nothing was saved yet."""
    access.read(subject, binding, "session.record_use")
    scope = binding.scope

    def write(conn: Connection) -> None:
        if before is not None:
            before(conn)
        try:
            apply_use(conn, scope, key, session_id, None, request)
        except Refused as refusal:
            if refusal.code not in CONTESTED:
                raise
            unit = lock_serial(conn, request.serial)
            if unit is None:
                raise Refused(422, "unknown_serial", ("serial",)) from refusal
            conn.execute(
                _ADD,
                dict(
                    event=key,
                    serial=unit[0].id,
                    session=session_id,
                    version=request.serial_version,
                    reason=refusal.code,
                    actor=scope.principal_id,
                ),
            )

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "session.use_claimed",
        request.occurred_at,
        claim_content(session_id, request),
        write,
    )
    with scoped_transaction(access.engine, scope) as conn:
        claim = conn.execute(_CLAIM, {"event": key}).one()
        accepted = claim.decision == "accepted"
        return Claimed(
            ClaimResult(
                receipt=to_receipt(receipt),
                decision=claim.decision,
                reason=claim.reason,
                dispute_id=claim.dispute_id,
                use=load_use(conn, session_id) if accepted else None,
                session=load_session(conn, session_id, access.patients),
            ),
            created,
        )


def read_disputes(access: Access, subject: str, binding: Binding) -> DisputeList:
    access.read(subject, binding, "stock.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        rows = [dict(row) for row in conn.execute(_DISPUTES).mappings()]
    found: dict[UUID, tuple[dict[str, object], list[Claim]]] = {}
    for row in rows:
        header = {name: row.pop(name) for name in _HEADER}
        row["serial"] = row.pop("claimed_serial")
        row["expected_version"] = row.pop("claimed_version")
        found.setdefault(header["dispute_id"], (header, []))[1].append(
            Claim.model_validate(row)
        )
    return DisputeList(
        disputes=tuple(
            Dispute.model_validate({**header, "claims": tuple(claims)})
            for header, claims in found.values()
        )
    )
