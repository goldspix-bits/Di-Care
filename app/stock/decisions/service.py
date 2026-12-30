"""Correct a counted difference, but only when somebody independent agrees."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.events.moment import before_adding
from app.identity.access import Access, Binding
from app.identity.proof import use_proof
from app.identity.scope import scoped_transaction
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt
from app.stock.decisions.contracts import (
    Adjustment,
    AdjustmentList,
    AdjustmentRequest,
    AdjustmentResult,
    Decision,
    DecisionRequest,
    ReversalRequest,
)

DECIDE = "stock.adjustment.decide"
_REFUSED: dict[str, tuple[int, str, Literal["never", "after_refresh"]]] = {
    "DC016": (403, "step_up_required", "never"),
    "DC040": (404, "not_found", "never"),
    "DC041": (409, "already_decided", "after_refresh"),
    "DC042": (403, "not_independent", "never"),
    "DC043": (409, "superseded", "after_refresh"),
    "DC044": (409, "late_movement", "never"),
    "DC045": (409, "already_requested", "after_refresh"),
    "DC046": (409, "not_reversible", "never"),
    "DC047": (409, "not_now", "never"),
    "DC048": (409, "labelled_units_missing", "never"),
}
# The database fills in the case of a reversal, the lot, the quantity and the revision.
_REQUEST = text("""
    INSERT INTO public.adjustment
        (operator_id, site_id, entity_id, id, case_id, cause, evidence_ref, reverses_id,
         actor_id)
    VALUES (:operator, :site, :entity, :event, :case, :cause, :evidence, :reverses, :actor)
""")
_DECIDE = text("""
    SELECT public.decide_adjustment(:event, :target, :verdict, :proof, :reason)
""")
_READ = """
    SELECT a.id, a.case_id, a.revision, a.lot_id, a.delta, a.cause, a.evidence_ref,
           a.reverses_id, a.state, a.actor_id, a.created_at, d.id AS decision_id,
           d.verdict, d.reason, d.actor_id AS decided_by, d.acting_for,
           d.created_at AS decided_at, k.movement_id, l.snapshot_id, t.lot_code,
           i.code AS item_code, i.base_unit
    FROM public.adjustment a
    LEFT JOIN public.adjustment_decision d
      ON (d.operator_id, d.site_id, d.entity_key, d.adjustment_id)
         = (a.operator_id, a.site_id, a.entity_key, a.id)
    LEFT JOIN public.movement_link k
      ON (k.operator_id, k.site_id, k.entity_key, k.adjustment_id)
         = (a.operator_id, a.site_id, a.entity_key, a.id)
    LEFT JOIN LATERAL (SELECT * FROM public.variance_case c
        WHERE (c.operator_id, c.site_id, c.entity_key, c.id)
              = (a.operator_id, a.site_id, a.entity_key, a.case_id) LIMIT 1) c ON true
    LEFT JOIN LATERAL (SELECT * FROM public.count_line l
        WHERE (l.operator_id, l.site_id, l.entity_key, l.id)
              = (c.operator_id, c.site_id, c.entity_key, c.line_id) LIMIT 1) l ON true
    LEFT JOIN LATERAL (SELECT * FROM public.stock_lot t
        WHERE (t.operator_id, t.site_id, t.entity_key, t.id)
              = (a.operator_id, a.site_id, a.entity_key, a.lot_id) LIMIT 1) t ON true
    LEFT JOIN LATERAL (SELECT * FROM public.stock_item i
        WHERE (i.operator_id, i.site_id, i.entity_key, i.id)
              = (t.operator_id, t.site_id, t.entity_key, t.item_id) LIMIT 1) i ON true
"""
_REVERSIBLE = """
    WHERE a.state = 'posted' AND a.reverses_id IS NULL AND NOT EXISTS (
        SELECT 1 FROM public.adjustment r
        WHERE (r.operator_id, r.site_id, r.entity_key, r.reverses_id)
              = (a.operator_id, a.site_id, a.entity_key, a.id)
          AND r.state IN ('open', 'posted'))
    -- A newer count speaks for the lot, so nothing older is taken back.
    AND NOT EXISTS (
        SELECT 1 FROM public.count_line n
        JOIN public.count_snapshot p
          ON (p.operator_id, p.site_id, p.entity_key, p.id)
             = (n.operator_id, n.site_id, n.entity_key, n.snapshot_id)
        JOIN public.count_snapshot own
          ON (own.operator_id, own.site_id, own.entity_key, own.id)
             = (l.operator_id, l.site_id, l.entity_key, l.snapshot_id)
        WHERE (n.operator_id, n.site_id, n.entity_key, n.lot_id)
              = (a.operator_id, a.site_id, a.entity_key, a.lot_id)
          AND (p.cutoff, n.created_at, n.id) > (own.cutoff, l.created_at, l.id))
    ORDER BY a.created_at DESC, a.id LIMIT 200
"""


@dataclass(frozen=True)
class Changed:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: AdjustmentResult
    created: bool


def _view(row: Any) -> Adjustment:
    delta = format(row.delta, "f")
    decision = None
    if row.decision_id is not None:
        decision = Decision(
            decision_id=row.decision_id,
            verdict=row.verdict,
            reason=row.reason,
            decided_by=row.decided_by,
            acting_for=row.acting_for,
            decided_at=row.decided_at,
        )
    return Adjustment(
        adjustment_id=row.id,
        case_id=row.case_id,
        revision=row.revision,
        lot_id=row.lot_id,
        delta=delta.rstrip("0").rstrip(".") if "." in delta else delta,
        cause=row.cause,
        evidence_ref=row.evidence_ref,
        reverses_id=row.reverses_id,
        state=row.state,
        requested_by=row.actor_id,
        requested_at=row.created_at,
        decision=decision,
        movement_id=row.movement_id,
        count_id=row.snapshot_id,
        item_code=row.item_code,
        lot_code=row.lot_code,
        base_unit=row.base_unit,
    )


def _change(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    target: UUID | None,
    event_type: str,
    at: datetime,
    payload: dict[str, Any],
    write: Callable[[Connection], None],
) -> Changed:
    def guarded(conn: Connection) -> None:
        try:
            write(conn)
        except DBAPIError as exc:
            code = getattr(exc.orig, "sqlstate", None)
            if code == "42501":
                raise PermissionError from exc
            if code in _REFUSED:
                status, name, retry = _REFUSED[code]
                raise Refused(status, name, retry=retry) from exc
            raise

    receipt, created = run_command(
        access, subject, binding, key, event_type, at, payload, guarded
    )
    with scoped_transaction(access.engine, binding.scope) as conn:
        row = conn.execute(
            text(_READ + " WHERE a.id = :id"), {"id": target or receipt.event_id}
        ).one()
    result = AdjustmentResult(receipt=to_receipt(receipt), adjustment=_view(row))
    return Changed(result, created)


def _request(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    request: AdjustmentRequest | ReversalRequest,
    case_id: UUID | None,
    reverses: UUID | None,
) -> Changed:
    access.read(subject, binding, "stock.adjustment.request")
    scope = binding.scope

    def write(conn: Connection) -> None:
        conn.execute(
            _REQUEST,
            dict(
                operator=scope.operator_id,
                site=scope.site_id,
                entity=scope.entity_id,
                event=key,
                case=case_id,
                cause=request.cause,
                evidence=request.evidence_ref,
                reverses=reverses,
                actor=scope.principal_id,
            ),
        )

    names = {"case_id": case_id, "reverses_id": reverses}
    return _change(
        access,
        subject,
        binding,
        key,
        None,
        "stock.adjustment_requested",
        request.requested_at,
        {
            **{name: str(value) for name, value in names.items() if value},
            **request.model_dump(mode="json"),
        },
        write,
    )


def request_adjustment(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    case_id: UUID,
    request: AdjustmentRequest,
) -> Changed:
    """Ask to post the difference of a case. Nothing moves yet."""
    return _request(access, subject, binding, key, request, case_id, None)


def request_reversal(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    adjustment_id: UUID,
    request: ReversalRequest,
) -> Changed:
    """Ask to take back a posted adjustment. It needs its own decision."""
    return _request(access, subject, binding, key, request, None, adjustment_id)


def decide_adjustment(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    adjustment_id: UUID,
    request: DecisionRequest,
) -> Changed:
    access.read(subject, binding, DECIDE)

    def write(conn: Connection) -> None:
        before_adding(conn, binding.scope)
        use_proof(conn, request.proof_id, DECIDE, f"adjustment/{adjustment_id}", key)
        conn.execute(
            _DECIDE,
            dict(
                event=key,
                target=adjustment_id,
                verdict=request.verdict,
                proof=request.proof_id,
                reason=request.reason,
            ),
        )

    return _change(
        access,
        subject,
        binding,
        key,
        adjustment_id,
        "stock.adjustment_decided",
        request.decided_at,
        {"adjustment_id": str(adjustment_id), **request.model_dump(mode="json")},
        write,
    )


def read_adjustments(
    access: Access,
    subject: str,
    binding: Binding,
    case_id: UUID | None = None,
    reversible: bool = False,
) -> AdjustmentList:
    """The history of one case, or the oldest 200 requests without a decision.

    `reversible` gives the newest 200 corrections that can still be taken back.
    """
    access.read(subject, binding, "stock.adjustment.read")
    query = " WHERE a.state = 'open' ORDER BY a.created_at, a.id LIMIT 200"
    if reversible:
        query = _REVERSIBLE
    if case_id is not None:
        query = " WHERE a.case_id = :case ORDER BY a.revision"
    with scoped_transaction(access.engine, binding.scope) as conn:
        rows = conn.execute(text(_READ + query), {"case": case_id} if case_id else {})
        return AdjustmentList(adjustments=tuple(_view(row) for row in rows))
