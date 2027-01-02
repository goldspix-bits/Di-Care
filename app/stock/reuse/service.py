"""Approve reuse, test each cleaned dialyzer, discard one, and check one beforehand."""

from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.identity.access import Access, Binding
from app.identity.proof import use_proof
from app.identity.scope import scoped_transaction
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt
from app.stock.issue.eligibility import Unit, check_unit
from app.stock.issue.service import BY_SERIAL, load_serials
from app.stock.reuse.contracts import (
    DialyzerCheck,
    DialyzerItem,
    DialyzerResult,
    DiscardRequest,
    PolicyResult,
    ReleaseTest,
    ReuseDecision,
    ReuseEnd,
    ReusePolicies,
    ReusePolicy,
    ReusePolicyRequest,
)

DECIDE = "reuse.decide"
_REFUSED: dict[str, tuple[int, str, Literal["never", "after_refresh"]]] = {
    # One discard for each unit.
    "23505": (409, "already_discarded", "after_refresh"),
    "DC016": (403, "step_up_required", "never"),
    "DC080": (404, "not_found", "never"),
    "DC081": (409, "already_decided", "after_refresh"),
    "DC082": (403, "not_independent", "never"),
    "DC100": (409, "reuse_not_approved", "never"),
    "DC101": (409, "no_test_due", "after_refresh"),
    "DC103": (409, "already_discarded", "after_refresh"),
}
_POLICIES = """
    SELECT p.id AS policy_id, p.item_id, i.code AS item_code, p.max_uses,
           p.min_volume_pct, p.evidence_ref, p.reason, p.actor_id AS requested_by,
           p.created_at AS requested_at, d.actor_id AS decided_by,
           d.created_at AS decided_at,
           CASE WHEN d.id IS NULL THEN 'open' WHEN d.verdict = 'reject' THEN 'rejected'
                WHEN e.id IS NOT NULL THEN 'ended'
                WHEN f.policy_id = p.id THEN 'in_force' ELSE 'replaced' END AS state
    FROM public.reuse_policy p
    LEFT JOIN public.stock_item i
      ON (i.operator_id, i.site_id, i.entity_key, i.id)
         = (p.operator_id, p.site_id, p.entity_key, p.item_id)
    LEFT JOIN public.reuse_decision d
      ON (d.operator_id, d.site_id, d.entity_key, d.policy_id)
         = (p.operator_id, p.site_id, p.entity_key, p.id) AND d.verdict <> 'end'
    LEFT JOIN public.reuse_decision e
      ON (e.operator_id, e.site_id, e.entity_key, e.policy_id)
         = (p.operator_id, p.site_id, p.entity_key, p.id) AND e.verdict = 'end'
    LEFT JOIN LATERAL public.reuse_policy_at(p.item_id, clock_timestamp()) f ON true
"""
Done = tuple[PolicyResult, bool]
DoneUnit = tuple[DialyzerResult, bool]


def _change(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    event_type: str,
    at: datetime,
    payload: dict[str, Any],
    write: Callable[[Connection], object],
) -> tuple[Any, bool]:
    def guarded(conn: Connection) -> None:
        try:
            write(conn)
        except DBAPIError as exc:
            code = getattr(exc.orig, "sqlstate", None)
            if code == "42501":
                raise PermissionError from exc
            if code == "23503":
                raise Refused(422, "unknown_item", ("item_id",)) from exc
            if code in _REFUSED:
                status, name, retry = _REFUSED[code]
                raise Refused(status, name, retry=retry) from exc
            raise

    return run_command(access, subject, binding, key, event_type, at, payload, guarded)


def _base(binding: Binding, key: UUID) -> dict[str, UUID | None]:
    scope = binding.scope
    return dict(
        operator=scope.operator_id,
        site=scope.site_id,
        entity=scope.entity_id,
        actor=scope.principal_id,
        id=key,
    )


def _policy(access: Access, binding: Binding, policy_id: UUID) -> ReusePolicy:
    with scoped_transaction(access.engine, binding.scope) as conn:
        row = conn.execute(text(_POLICIES + " WHERE p.id = :id"), {"id": policy_id})
        return ReusePolicy(**row.mappings().one())


def request_policy(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    request: ReusePolicyRequest,
) -> Done:
    access.read(subject, binding, "reuse.request")
    values = dict(**_base(binding, key), **request.model_dump())

    def write(conn: Connection) -> None:
        conn.execute(
            text("""
                INSERT INTO public.reuse_policy (operator_id, site_id, entity_id, id,
                    item_id, max_uses, min_volume_pct, evidence_ref, reason, actor_id)
                VALUES (:operator, :site, :entity, :id, :item_id, :max_uses,
                    :min_volume_pct, :evidence_ref, :reason, :actor)"""),
            values,
        )

    receipt, created = _change(
        access, subject, binding, key, "reuse.requested", request.requested_at,
        request.model_dump(mode="json"), write,
    )  # fmt: skip
    policy = _policy(access, binding, key)
    return PolicyResult(receipt=to_receipt(receipt), policy=policy), created


def decide_policy(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    policy_id: UUID,
    request: ReuseDecision | ReuseEnd,
) -> Done:
    """Only the medical director. To end reuse needs no second factor."""
    access.read(subject, binding, DECIDE)
    ends = isinstance(request, ReuseEnd)
    proof = None if isinstance(request, ReuseEnd) else request.proof_id
    values = dict(
        event=key,
        target=policy_id,
        verdict="end" if isinstance(request, ReuseEnd) else request.verdict,
        proof=proof,
        reason=request.reason,
    )

    def write(conn: Connection) -> None:
        if proof is not None:
            use_proof(conn, proof, DECIDE, f"reuse/{policy_id}", key)
        conn.execute(
            text(
                "SELECT public.decide_reuse(:event, :target, :verdict, :proof, :reason)"
            ),
            values,
        )

    at = request.ended_at if isinstance(request, ReuseEnd) else request.decided_at
    receipt, created = _change(
        access, subject, binding, key, "reuse.ended" if ends else "reuse.decided", at,
        {"policy_id": str(policy_id), **request.model_dump(mode="json")}, write,
    )  # fmt: skip
    policy = _policy(access, binding, policy_id)
    return PolicyResult(receipt=to_receipt(receipt), policy=policy), created


def read_policies(access: Access, subject: str, binding: Binding) -> ReusePolicies:
    access.read(subject, binding, "reuse.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        found = conn.execute(
            text(
                _POLICIES + " ORDER BY (d.id IS NULL) DESC, p.created_at DESC LIMIT 100"
            )
        ).mappings()
        policies = tuple(ReusePolicy(**row) for row in found)
        items = conn.execute(
            text("""
                SELECT i.id AS item_id, i.code FROM public.stock_item i
                WHERE EXISTS (
                    SELECT FROM public.stock_lot l
                    JOIN public.serial_unit s
                      ON (s.operator_id, s.site_id, s.entity_key, s.lot_id)
                         = (l.operator_id, l.site_id, l.entity_key, l.id)
                    WHERE (l.operator_id, l.site_id, l.entity_key, l.item_id)
                          = (i.operator_id, i.site_id, i.entity_key, i.id))
                ORDER BY i.code COLLATE "C" LIMIT 200""")
        ).mappings()
        return ReusePolicies(
            policies=policies, items=tuple(DialyzerItem(**row) for row in items)
        )


def _unit(conn: Connection, serial: str) -> Any:
    found = load_serials(conn, BY_SERIAL, {"serial": serial})
    if not found:
        raise Refused(404, "not_found")
    return found[0]


def _on_unit(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    serial: str,
    request: ReleaseTest | DiscardRequest,
    event_type: str,
    at: datetime,
    insert: str,
) -> DoneUnit:
    def write(conn: Connection) -> None:
        unit = conn.scalar(
            # A unit that was sent to another place is no longer here.
            text("""SELECT s.id FROM public.serial_unit s
                WHERE s.normalized_serial = :serial AND s.state <> 'SENT'"""),
            {"serial": serial},
        )
        if unit is None:
            raise Refused(404, "not_found")
        conn.execute(
            text(insert),
            dict(**_base(binding, key), serial=unit, **request.model_dump()),
        )

    receipt, created = _change(
        access, subject, binding, key, event_type, at,
        {"serial": serial, **request.model_dump(mode="json")}, write,
    )  # fmt: skip
    with scoped_transaction(access.engine, binding.scope) as conn:
        unit = _unit(conn, serial)
    return DialyzerResult(receipt=to_receipt(receipt), serial=unit), created


def record_test(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    serial: str,
    request: ReleaseTest,
) -> DoneUnit:
    """Release the unit for one more use, or discard it if the test failed."""
    access.read(subject, binding, "reuse.test")
    # The trigger fills in the use and the outcome.
    return _on_unit(
        access, subject, binding, key, serial, request, "reuse.tested",
        request.tested_at,
        """INSERT INTO public.reuse_release (operator_id, site_id, entity_id, id,
               serial_id, after_use, volume_pct, leak_passed, disinfectant_clear,
               label_readable, passed, evidence_ref, actor_id)
           VALUES (:operator, :site, :entity, :id, :serial, 1, :volume_pct, :leak_passed,
               :disinfectant_clear, :label_readable, false, :evidence_ref, :actor)""",
    )  # fmt: skip


def discard(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    serial: str,
    request: DiscardRequest,
) -> DoneUnit:
    """Always possible, whatever the state of the unit or of a session."""
    access.read(subject, binding, "stock.discard")
    return _on_unit(
        access, subject, binding, key, serial, request, "stock.unit_discarded",
        request.discarded_at,
        """INSERT INTO public.serial_discard (operator_id, site_id, entity_id, id,
               serial_id, reason, actor_id)
           VALUES (:operator, :site, :entity, :id, :serial, :reason, :actor)""",
    )  # fmt: skip


def check_dialyzer(
    access: Access, subject: str, binding: Binding, session_id: UUID, serial: str
) -> DialyzerCheck:
    """Find a wrong dialyzer before the start. The use is still checked when recorded."""
    for action in ("session.read", "stock.read"):
        access.read(subject, binding, action)
    with scoped_transaction(access.engine, binding.scope) as conn:
        session = conn.execute(
            text("SELECT patient_ref FROM public.care_session WHERE id = :id"),
            {"id": session_id},
        ).one_or_none()
        if session is None:
            raise Refused(404, "not_found")
        unit = _unit(conn, serial)
        day = conn.scalar(
            text("SELECT timezone(s.timezone, now())::date FROM public.site s")
        )
        assert day is not None
        blocked: str | None = conn.scalar(
            text("SELECT public.reuse_block(:unit, clock_timestamp())"),
            {"unit": unit.serial_id},
        )
    problem: str | None
    try:
        check_unit(
            Unit(
                owner=unit.owner,
                state=unit.detail or unit.state,
                version=unit.version,
                max_uses=unit.max_uses,
                uses=unit.uses,
                patient=unit.patient_id,
                expiry=unit.expiry,
                in_use=unit.in_use,
            ),
            patient=session.patient_ref,
            version=unit.version,
            day=day,
            # Staff compare a patient's own dialyzer by eye when they record its use.
            byo_checked=unit.owner == "BYO",
        )
        problem = blocked
    except Refused as refusal:
        problem = refusal.code
    return DialyzerCheck(serial=unit, problem=problem, day=day)
