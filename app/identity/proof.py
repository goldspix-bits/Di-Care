"""Single-use proof of a fresh second factor for one action on one object."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import Connection, text

from app.identity.scope import Scope
from app.sessions.lifecycle import Refused


@dataclass(frozen=True)
class Evidence:
    """What the identity provider signed. Never build this from a request."""

    acr: str
    authenticated_at: datetime


@dataclass(frozen=True)
class Proof:
    proof_id: UUID
    expires_at: datetime


def issue_proof(
    conn: Connection, scope: Scope, action: str, object_ref: str, evidence: Evidence
) -> Proof:
    """Store a proof on the caller's scoped transaction. The caller authorizes."""
    row = conn.execute(
        text("""INSERT INTO public.step_up_proof
            (operator_id, site_id, entity_id, assignment_id, action, object_ref, acr,
             authenticated_at, expires_at, actor_id)
            VALUES (:operator, :site, :entity, :assignment, :action, :object, :acr,
                    :at, 'infinity', :actor)
            RETURNING id, expires_at"""),
        dict(
            operator=scope.operator_id,
            site=scope.site_id,
            entity=scope.entity_id,
            assignment=scope.assignment_id,
            action=action,
            object=object_ref,
            acr=evidence.acr,
            at=evidence.authenticated_at,
            actor=scope.principal_id,
        ),
    ).one()
    return Proof(row.id, row.expires_at)


def use_proof(
    conn: Connection, proof_id: UUID, action: str, object_ref: str, event_id: UUID
) -> None:
    """Spend the proof in the transaction of the command that it approves.

    Row security limits it to the same person, assignment and scope. A second
    command waits for this one and is then refused. If this one rolls back, its
    proof stays usable until it expires.
    """
    used = conn.execute(
        text("""UPDATE public.step_up_proof SET consumed_event = :event
            WHERE id = :proof AND action = :action AND object_ref = :object
              AND consumed_event IS NULL AND clock_timestamp() < expires_at"""),
        dict(event=event_id, proof=proof_id, action=action, object=object_ref),
    )
    if used.rowcount != 1:
        raise Refused(403, "step_up_required")
