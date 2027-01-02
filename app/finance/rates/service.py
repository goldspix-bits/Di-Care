"""Change a rate, but only when somebody independent agrees."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.finance.comparison.terms import BillingTerm
from app.finance.rates.contracts import (
    RateBoard,
    RateChange,
    RateDecision,
    RateDecisionRequest,
    RateEndRequest,
    RateLine,
    RatePrice,
    RateRequest,
    RateResult,
    ServiceRate,
)
from app.identity.access import Access, Binding
from app.identity.proof import use_proof
from app.identity.scope import scoped_transaction
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt

DECIDE = "finance.rate.decide"
_REFUSED: dict[str, tuple[int, str, Literal["never", "after_refresh"]]] = {
    "DC016": (403, "step_up_required", "never"),
    "DC141": (409, "rate_overlap", "after_refresh"),
    "DC142": (404, "not_found", "after_refresh"),
    "DC143": (409, "already_decided", "after_refresh"),
    "DC144": (403, "not_independent", "never"),
    "DC145": (409, "not_now", "never"),
    "DC146": (422, "rate_already_used", "never"),
    "DC147": (409, "already_requested", "after_refresh"),
    "23P01": (409, "rate_overlap", "after_refresh"),
}
_KEY = """setting_code AS setting, payer_code AS payer, contract_code AS contract,
    package_code AS package, service_code AS service, disposition"""
_REQUEST = text("""
    INSERT INTO public.rate_change
        (operator_id, site_id, entity_id, id, kind, replaces_id, setting_code, payer_code,
         contract_code, package_code, service_code, disposition, package_version,
         amount_minor, currency, source_ref, inclusions, extras, effective_from,
         effective_until, actor_id)
    VALUES (:operator, :site, :entity, :event, :kind, :replaces, :setting, :payer,
            :contract, :package, :service, :disposition, :version, :amount, :currency,
            :source, :inclusions, CAST(:extras AS jsonb), :start, :until, :actor)
""")
_CHANGES = """
    SELECT c.id AS change_id, c.kind, c.replaces_id, c.amount_minor, c.currency,
           c.effective_from, c.effective_until, c.source_ref, c.inclusions, c.extras,
           c.state, c.actor_id AS requested_by, c.created_at AS requested_at,
           c.setting_code AS setting, c.payer_code AS payer, c.contract_code AS contract,
           c.package_code AS package, c.service_code AS service, c.disposition,
           (SELECT r.amount_minor FROM public.service_rate r
            WHERE (r.operator_id, r.rate_revision) = (c.operator_id, c.replaces_id))
               AS present_amount_minor,
           d.verdict, d.reason, d.actor_id AS decided_by, d.acting_for,
           d.created_at AS decided_at
    FROM public.rate_change c
    LEFT JOIN public.rate_decision d
      ON (d.operator_id, d.change_id) = (c.operator_id, c.id)
"""


@dataclass(frozen=True)
class Changed:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: RateResult
    created: bool


def _change(row: Any) -> RateChange:
    found = dict(row)
    decision = {k: found.pop(k) for k in RateDecision.model_fields}
    return RateChange(
        **found, decision=RateDecision(**decision) if decision["verdict"] else None
    )


def _run(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    target: UUID,
    event_type: str,
    at: datetime,
    payload: dict[str, Any],
    write: Callable[[Connection], None],
) -> Changed:
    if binding.scope.entity_id is None:
        raise Refused(422, "entity_required")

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
        row = (
            conn.execute(text(_CHANGES + " WHERE c.id = :id"), {"id": target})
            .mappings()
            .one()
        )
        return Changed(
            RateResult(receipt=to_receipt(receipt), change=_change(row)), created
        )


def _add(
    conn: Connection,
    binding: Binding,
    key: UUID,
    kind: str,
    asked: RatePrice | RateEndRequest,
    line: dict[str, Any],
) -> None:
    scope = binding.scope
    priced = asked if isinstance(asked, RatePrice) else None
    conn.execute(
        _REQUEST,
        dict(
            operator=scope.operator_id,
            site=scope.site_id,
            entity=scope.entity_id,
            actor=scope.principal_id,
            event=key,
            kind=kind,
            start=asked.effective_from,
            source=asked.source_ref,
            amount=priced.amount_minor if priced else None,
            until=priced.effective_until if priced else None,
            inclusions=list(priced.inclusions) if priced else [],
            extras=json.dumps(
                [e.model_dump() for e in priced.extras] if priced else []
            ),
            **line,
        ),
    )


def request_rate(
    access: Access, subject: str, binding: Binding, key: UUID, request: RateRequest
) -> Changed:
    access.read(subject, binding, "finance.rate.request")
    line = request.model_dump(
        mode="json",
        include={
            "setting", "payer", "contract", "package", "service", "disposition",
            "currency",
        },
    )  # fmt: skip
    line |= {"replaces": None, "version": 1}
    return _run(
        access,
        subject,
        binding,
        key,
        key,
        "finance.rate_requested",
        request.requested_at,
        request.model_dump(mode="json"),
        lambda conn: _add(conn, binding, key, "add", request, line),
    )


def request_change(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    rate_id: UUID,
    request: RatePrice | RateEndRequest,
) -> Changed:
    """Another price from a day on, or none any more."""
    access.read(subject, binding, "finance.rate.request")
    kind = "replace" if isinstance(request, RatePrice) else "end"

    def write(conn: Connection) -> None:
        present = (
            conn.execute(
                text(f"""SELECT {_KEY}, currency, package_version
                         FROM public.service_rate WHERE rate_revision = :id"""),
                {"id": rate_id},
            )
            .mappings()
            .one_or_none()
        )
        if present is None:
            raise Refused(404, "not_found")
        line = dict(present)
        line["version"] = line.pop("package_version") + 1
        if kind == "end":
            line["currency"] = None
        _add(conn, binding, key, kind, request, {**line, "replaces": rate_id})

    return _run(
        access,
        subject,
        binding,
        key,
        key,
        "finance.rate_requested",
        request.requested_at,
        {"replaces_id": str(rate_id), "kind": kind, **request.model_dump(mode="json")},
        write,
    )


def decide_rate(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    change_id: UUID,
    request: RateDecisionRequest,
) -> Changed:
    access.read(subject, binding, DECIDE)

    def write(conn: Connection) -> None:
        use_proof(conn, request.proof_id, DECIDE, f"rate/{change_id}", key)
        conn.execute(
            text("SELECT public.decide_rate(:event, :target, :verdict, :proof, :why)"),
            dict(
                event=key,
                target=change_id,
                verdict=request.verdict,
                proof=request.proof_id,
                why=request.reason,
            ),
        )

    return _run(
        access,
        subject,
        binding,
        key,
        change_id,
        "finance.rate_decided",
        request.decided_at,
        {"change_id": str(change_id), **request.model_dump(mode="json")},
        write,
    )


def read_rates(
    access: Access, subject: str, binding: Binding, terms: tuple[BillingTerm, ...] = ()
) -> RateBoard:
    """The rates of today and later first, then those that ended. At most 500."""
    access.read(subject, binding, "finance.rate.read")
    if binding.scope.entity_id is None:
        raise Refused(422, "entity_required")
    with scoped_transaction(access.engine, binding.scope) as conn:
        # The day of the centre, as for every change of a rate.
        today: date = conn.execute(
            text("""SELECT timezone(s.timezone, clock_timestamp())::date
                FROM public.site s""")
        ).scalar_one()
        rows = conn.execute(
            text(f"""
                SELECT r.*, c.source_ref, coalesce(c.inclusions, '{{}}') AS inclusions,
                       coalesce(c.extras, '[]') AS extras
                FROM (SELECT operator_id, rate_revision AS rate_id, {_KEY},
                             package_version, amount_minor, currency, effective_from,
                             effective_until
                      FROM public.service_rate
                      ORDER BY coalesce(effective_until > :today, true) DESC,
                               effective_from DESC, rate_revision LIMIT 500) r
                LEFT JOIN public.rate_change c
                  ON (c.operator_id, c.id) = (r.operator_id, r.rate_id)
                ORDER BY coalesce(r.effective_until > :today, true) DESC,
                         r.payer, r.service, r.effective_from DESC, r.rate_id"""),
            {"today": today},
        ).mappings()
        rates = tuple(
            ServiceRate(**{k: v for k, v in row.items() if k != "operator_id"})
            for row in rows
        )
        changes = conn.execute(
            text(
                _CHANGES
                + " ORDER BY c.state <> 'open', c.created_at DESC, c.id LIMIT 100"
            )
        ).mappings()
        found = tuple(_change(row) for row in changes)
    priced = {
        (r.setting, r.payer, r.contract, r.package, r.service)
        for r in rates
        if r.effective_from <= today
        and (r.effective_until is None or today < r.effective_until)
    }
    missing = {
        term.rate_key: term.ownership
        for term in terms
        if tuple(term.rate_key.model_dump().values()) not in priced
    }
    return RateBoard(
        today=today,
        rates=rates,
        changes=found,
        unpriced=tuple(
            RateLine(**key.model_dump(), disposition=ownership)  # type: ignore[arg-type]
            for key, ownership in missing.items()
        ),
    )
