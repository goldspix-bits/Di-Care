"""Give and end access. The database holds the rules: two people for every grant."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.identity.access import Access, Binding
from app.identity.proof import use_proof
from app.identity.scope import scoped_transaction
from app.people.contracts import (
    AccessDecision,
    AccessEnd,
    AccessRequest,
    AccessResult,
    Grant,
    HeadOfficeRequest,
    OpenRequest,
    People,
)
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt

DECIDE = "access.decide"
SHOWN = 500
_REFUSED: dict[str, tuple[int, str, Literal["never", "after_refresh"]]] = {
    "DC016": (403, "step_up_required", "never"),
    "DC080": (404, "not_found", "never"),
    "DC081": (409, "already_decided", "after_refresh"),
    "DC082": (403, "not_independent", "never"),
    "DC083": (409, "period_over", "never"),
    "DC084": (409, "has_role_here", "after_refresh"),
    "DC085": (409, "already_ended", "after_refresh"),
    "DC086": (403, "own_access", "never"),
}
_REQUEST = text("""
    SELECT public.request_access(:event, :issuer, :account, :name, :role, :starts, :ends,
        :reason)
""")
_DECIDE = text(
    "SELECT public.decide_access(:event, :target, :verdict, :proof, :reason)"
)
_END = text("SELECT public.end_access(:event, :target, :reason)")


@dataclass(frozen=True)
class Done:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: AccessResult
    created: bool


def _change(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    target: UUID | None,
    event_type: str,
    at: datetime,
    payload: dict[str, Any],
    write: Callable[[Connection], object],
) -> Done:
    def guarded(conn: Connection) -> None:
        try:
            write(conn)
        except DBAPIError as exc:
            code = getattr(exc.orig, "sqlstate", None)
            if code == "42501":
                raise PermissionError from exc
            if code == "23514":
                raise Refused(422, "invalid_period", ("starts_at",)) from exc
            if code in _REFUSED:
                status, name, retry = _REFUSED[code]
                raise Refused(status, name, retry=retry) from exc
            raise

    receipt, created = run_command(
        access, subject, binding, key, event_type, at, payload, guarded
    )
    result = AccessResult(receipt=to_receipt(receipt), id=target or receipt.event_id)
    return Done(result, created)


def request_access(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    request: AccessRequest | HeadOfficeRequest,
) -> Done:
    access.read(subject, binding, "access.request")
    role = request.role if isinstance(request, AccessRequest) else "headoffice"
    values = dict(
        event=key,
        # The person signs in where everybody does. Nobody can name another issuer.
        issuer=access.issuer,
        account=request.account,
        name=request.person_name,
        role=role,
        starts=request.starts_at,
        ends=request.expires_at,
        reason=request.reason,
    )
    return _change(
        access, subject, binding, key, None, "access.requested", request.requested_at,
        {**request.model_dump(mode="json"), "role": role},
        lambda conn: conn.execute(_REQUEST, values),
    )  # fmt: skip


def decide_access(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    request_id: UUID,
    request: AccessDecision,
) -> Done:
    """Approve or reject. The access works as soon as this is saved."""
    access.read(subject, binding, DECIDE)

    def write(conn: Connection) -> None:
        use_proof(conn, request.proof_id, DECIDE, f"access/{request_id}", key)
        conn.execute(
            _DECIDE,
            dict(
                event=key,
                target=request_id,
                verdict=request.verdict,
                proof=request.proof_id,
                reason=request.reason,
            ),
        )

    return _change(
        access, subject, binding, key, request_id, "access.decided", request.decided_at,
        {"request_id": str(request_id), **request.model_dump(mode="json")}, write,
    )  # fmt: skip


def end_access(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    grant_id: UUID,
    request: AccessEnd,
) -> Done:
    """End it at once. One administrator is enough, because nobody gains by it."""
    access.read(subject, binding, "access.end")
    values = dict(event=key, target=grant_id, reason=request.reason)
    return _change(
        access, subject, binding, key, grant_id, "access.ended", request.ended_at,
        {"grant_id": str(grant_id), **request.model_dump(mode="json")},
        lambda conn: conn.execute(_END, values),
    )  # fmt: skip


def _state(
    row: Any, model: str | None, now: datetime
) -> Literal["planned", "waiting", "active", "expired", "ended"]:
    if row.revoked_at is not None:
        return "ended"
    if row.expires_at <= now:
        return "expired"
    if model is not None and (row.sync_state, row.model_version) != ("synced", model):
        return "waiting"
    return "planned" if now < row.starts_at else "active"


def read_people(access: Access, subject: str, binding: Binding) -> People:
    access.read(subject, binding, "access.read")
    now = datetime.now(UTC)
    try:
        with scoped_transaction(access.engine, binding.scope) as conn:
            rows = conn.execute(text("SELECT * FROM public.list_access()")).all()
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == "42501":
            raise PermissionError from exc
        raise
    shown = rows[:SHOWN]
    return People(
        requests=tuple(
            OpenRequest(
                request_id=row.id,
                account=row.subject,
                person_name=row.person_name,
                role=row.relation,
                starts_at=row.starts_at,
                expires_at=row.expires_at,
                reason=row.reason,
                requested_by=row.requested_by,
                requested_at=row.requested_at,
            )
            for row in shown
            if row.kind == "request"
        ),
        grants=tuple(
            Grant(
                grant_id=row.id,
                person=row.principal_id,
                account=row.subject,
                person_name=row.person_name,
                role=row.relation,
                state=_state(row, access.policy_model, now),
                starts_at=row.starts_at,
                expires_at=row.expires_at,
                ended_at=row.revoked_at,
                covers_for=row.covers_for,
                requested_by=row.requested_by,
                approved_by=row.decided_by,
                ended_by=row.ended_by,
            )
            for row in shown
            if row.kind == "grant"
        ),
        more=len(rows) > SHOWN,
    )
