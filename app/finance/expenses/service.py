"""Post an expense, but only when somebody independent agrees."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.finance.expenses.contracts import (
    Expense,
    ExpenseDecision,
    ExpenseDecisionRequest,
    ExpenseExport,
    ExpenseFacts,
    ExpenseList,
    ExpenseRequest,
    ExpenseResult,
    ExpenseReversalRequest,
)
from app.finance.expenses.policy import ExpensePolicy
from app.identity.access import Access, Binding
from app.identity.proof import use_proof
from app.identity.scope import scoped_transaction
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt

DECIDE = "finance.expense.decide"
_REFUSED: dict[str, tuple[int, str, Literal["never", "after_refresh"]]] = {
    "DC016": (403, "step_up_required", "never"),
    "DC050": (404, "not_found", "never"),
    "DC051": (409, "duplicate_source", "never"),
    "DC052": (409, "already_decided", "after_refresh"),
    "DC053": (403, "not_independent", "never"),
    "DC054": (409, "already_requested", "after_refresh"),
    "DC055": (409, "not_reversible", "never"),
    "DC056": (409, "not_accepted", "after_refresh"),
    "DC057": (409, "not_now", "never"),
}
# For a reversal, the database replaces the source, the currency and the amount.
_REQUEST = text("""
    INSERT INTO public.expense
        (operator_id, site_id, entity_id, id, source_ref, category, amount_minor,
         currency, reason, evidence_ref, reverses_id, actor_id)
    VALUES (:operator, :site, :entity, :event, :source, :category, :amount, :currency,
            :reason, :evidence, :reverses, :actor)
""")
_DECIDE = text("""
    SELECT public.decide_expense(:event, :target, :verdict, :proof, :reason)
""")
_READ = """
    SELECT e.*, d.id AS decision_id, d.verdict, d.reason AS why,
           d.actor_id AS decided_by, d.acting_for, d.created_at AS decided_at,
           l.id AS line_id, k.status, k.receiver_ref, EXISTS (
               SELECT FROM public.export_line b JOIN public.export_ack c
                 ON (c.operator_id, c.site_id, c.entity_key, c.line_id)
                    = (b.operator_id, b.site_id, b.entity_key, b.id)
               WHERE (b.operator_id, b.site_id, b.entity_key, b.original_line)
                     = (l.operator_id, l.site_id, l.entity_key, l.id)
                 AND c.status = 'accepted') AS taken_back
    FROM public.expense e
    LEFT JOIN public.expense_decision d
      ON (d.operator_id, d.site_id, d.entity_key, d.expense_id)
         = (e.operator_id, e.site_id, e.entity_key, e.id)
    LEFT JOIN public.export_line l
      ON (l.operator_id, l.site_id, l.entity_key, l.expense_id)
         = (e.operator_id, e.site_id, e.entity_key, e.id)
    LEFT JOIN LATERAL (
        SELECT a.status, a.receiver_ref FROM public.export_ack a
        WHERE (a.operator_id, a.site_id, a.entity_key, a.line_id)
              = (l.operator_id, l.site_id, l.entity_key, l.id)
        ORDER BY a.status = 'delayed', a.observed_at DESC LIMIT 1) k ON true
"""


@dataclass(frozen=True)
class Changed:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: ExpenseResult
    created: bool


def _view(row: Any) -> Expense:
    decision = export = None
    if row.decision_id is not None:
        decision = ExpenseDecision(
            decision_id=row.decision_id,
            verdict=row.verdict,
            reason=row.why,
            decided_by=row.decided_by,
            acting_for=row.acting_for,
            decided_at=row.decided_at,
        )
    if row.line_id is not None:
        export = ExpenseExport(
            line_id=row.line_id,
            status="reversed" if row.taken_back else row.status or "pending",
            receiver_ref=row.receiver_ref,
        )
    return Expense(
        expense_id=row.id,
        revision=row.revision,
        source_ref=row.source_ref,
        category=row.category,
        amount_minor=row.amount_minor,
        currency=row.currency,
        reason=row.reason,
        evidence_ref=row.evidence_ref,
        reverses_id=row.reverses_id,
        state=row.state,
        requested_by=row.actor_id,
        requested_at=row.created_at,
        decision=decision,
        export=export,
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
            text(_READ + " WHERE e.id = :id"), {"id": target or receipt.event_id}
        ).one()
    result = ExpenseResult(receipt=to_receipt(receipt), expense=_view(row))
    return Changed(result, created)


def _insert(conn: Connection, binding: Binding, key: UUID, **values: Any) -> None:
    scope = binding.scope
    given = dict(
        operator=scope.operator_id,
        site=scope.site_id,
        entity=scope.entity_id,
        actor=scope.principal_id,
        event=key,
        source="-",
        category="maintenance",
        amount=0,
        currency="-",
        reason=None,
        reverses=None,
    )
    conn.execute(_REQUEST, given | values)


def _keep_facts(
    conn: Connection, binding: Binding, key: UUID, facts: ExpenseFacts
) -> None:
    scope = binding.scope
    if facts.billed_on > conn.execute(text("SELECT current_date + 1")).scalar_one():
        raise Refused(422, "billed_in_future", ("billed_on",))
    if facts.evidence_id and not conn.scalar(
        text("SELECT true FROM public.evidence_file WHERE id = :id"),
        {"id": facts.evidence_id},
    ):
        raise Refused(422, "unknown_evidence", ("evidence_id",))
    conn.execute(
        text("""INSERT INTO public.expense_detail (operator_id, site_id, entity_id,
                    expense_id, supplier, billed_on, asset_ref, evidence_id, actor_id)
                VALUES (:operator, :site, :entity, :event, :supplier, :billed_on,
                    :asset_ref, :evidence_id, :actor)"""),
        dict(
            operator=scope.operator_id,
            site=scope.site_id,
            entity=scope.entity_id,
            actor=scope.principal_id,
            event=key,
            **facts.model_dump(),
        ),
    )


def request_expense(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    request: ExpenseRequest,
    policy: ExpensePolicy | None,
) -> Changed:
    """Enter one bill. Nothing is sent before somebody else approves it."""
    access.read(subject, binding, "finance.expense.request")

    def write(conn: Connection) -> None:
        # Inside the command, so that a repeated one keeps its first answer.
        if policy is None:
            raise Refused(409, "policy_missing", retry="never")
        if request.currency != policy.currency:
            raise Refused(422, "currency_mismatch", retry="never")
        if request.amount_minor > policy.limit_minor:
            raise Refused(422, "over_limit", retry="never")
        _insert(
            conn,
            binding,
            key,
            source=request.source_ref,
            category=request.category,
            amount=request.amount_minor,
            currency=request.currency,
            evidence=request.evidence_ref,
        )
        if request.facts:
            _keep_facts(conn, binding, key, request.facts)

    return _change(
        access,
        subject,
        binding,
        key,
        None,
        "finance.expense_requested",
        request.requested_at,
        # Without facts as before, so that a retry from an older page stays the same.
        request.model_dump(mode="json", exclude=None if request.facts else {"facts"}),
        write,
    )


def request_reversal(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    expense_id: UUID,
    request: ExpenseReversalRequest,
) -> Changed:
    """Ask to take back an exported expense. It needs its own decision."""
    access.read(subject, binding, "finance.expense.request")

    def write(conn: Connection) -> None:
        _insert(
            conn,
            binding,
            key,
            reason=request.reason,
            evidence=request.evidence_ref,
            reverses=expense_id,
        )

    return _change(
        access,
        subject,
        binding,
        key,
        None,
        "finance.expense_requested",
        request.requested_at,
        {"reverses_id": str(expense_id), **request.model_dump(mode="json")},
        write,
    )


def decide_expense(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    expense_id: UUID,
    request: ExpenseDecisionRequest,
) -> Changed:
    access.read(subject, binding, DECIDE)

    def write(conn: Connection) -> None:
        use_proof(conn, request.proof_id, DECIDE, f"expense/{expense_id}", key)
        conn.execute(
            _DECIDE,
            dict(
                event=key,
                target=expense_id,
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
        expense_id,
        "finance.expense_decided",
        request.decided_at,
        {"expense_id": str(expense_id), **request.model_dump(mode="json")},
        write,
    )


def read_expenses(access: Access, subject: str, binding: Binding) -> ExpenseList:
    """Open requests first, then the newest others. At most 200."""
    access.read(subject, binding, "finance.expense.read")
    query = " ORDER BY e.state <> 'open', e.created_at DESC, e.id LIMIT 200"
    with scoped_transaction(access.engine, binding.scope) as conn:
        rows = conn.execute(text(_READ + query))
        return ExpenseList(expenses=tuple(_view(row) for row in rows))
