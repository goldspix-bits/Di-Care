"""Send approved expenses to the receiver, each under one key until it answers.

No receiver is configured anywhere in the service. The caller supplies the client.
"""

from typing import Annotated, Literal
from uuid import UUID

import httpx
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from sqlalchemy import Connection, text
from sqlalchemy.exc import ProgrammingError

from app.finance.expenses.contracts import Reference
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.jobs.service import LostLease, finish_job, note_job, take_job

Sent = Literal["accepted", "rejected", "delayed", "unknown"]


class _Accepted(BaseModel):
    status: Literal["accepted"]
    receiver_ref: Reference


class _Other(BaseModel):
    status: Literal["rejected", "delayed"]
    receiver_ref: Reference | None = None


_ANSWER: TypeAdapter[_Accepted | _Other] = TypeAdapter(
    Annotated[_Accepted | _Other, Field(discriminator="status")]
)
_OPEN = text("""
    SELECT l.id, l.key, l.kind, o.key AS original_key, e.source_ref, e.category,
           e.amount_minor, e.currency, e.evidence_ref,
           (SELECT k.receiver_ref FROM public.export_ack k
            WHERE (k.operator_id, k.site_id, k.entity_key, k.line_id)
                  = (l.operator_id, l.site_id, l.entity_key, l.id)
              AND k.receiver_ref IS NOT NULL
            ORDER BY k.observed_at DESC LIMIT 1) AS receiver_ref,
           (SELECT k.receiver_ref FROM public.export_ack k
            WHERE (k.operator_id, k.site_id, k.entity_key, k.line_id)
                  = (l.operator_id, l.site_id, l.entity_key, l.original_line)
              AND k.status = 'accepted') AS reverses_ref
    FROM public.export_line l
    JOIN public.expense e
      ON (e.operator_id, e.site_id, e.entity_key, e.id)
         = (l.operator_id, l.site_id, l.entity_key, l.expense_id)
    LEFT JOIN public.export_line o
      ON (o.operator_id, o.site_id, o.entity_key, o.id)
         = (l.operator_id, l.site_id, l.entity_key, l.original_line)
    LEFT JOIN public.job_lease j
      ON (j.operator_id, j.site_id, j.entity_key, j.job_key)
         = (l.operator_id, l.site_id, l.entity_key, 'export:' || l.id)
    WHERE coalesce(j.lease_until <= clock_timestamp(), true) AND NOT EXISTS (
        SELECT FROM public.export_ack k
        WHERE (k.operator_id, k.site_id, k.entity_key, k.line_id)
              = (l.operator_id, l.site_id, l.entity_key, l.id)
          AND k.status <> 'delayed')
    -- Whoever waits longest since the last try. New lines cannot keep it back.
    ORDER BY coalesce(j.lease_until, l.created_at), l.id LIMIT :most
""")
_ACK = text("""
    INSERT INTO public.export_ack
        (operator_id, site_id, entity_id, line_id, status, receiver_ref, actor_id)
    VALUES (:operator, :site, :entity, :line, :status, :ref, :actor)
""")


def export_pending(
    access: Access,
    subject: str,
    binding: Binding,
    client: httpx.Client,
    seconds: int = 60,
    most: int = 100,
) -> tuple[tuple[UUID, Sent], ...]:
    """Try every line without a final answer once, unless another worker has it.

    A line that got no final answer is tried again after `seconds`. Keep that longer
    than the timeout of the client.
    """
    access.read(subject, binding, "finance.expense.export")
    scope = binding.scope
    with scoped_transaction(access.engine, scope) as conn:
        lines = conn.execute(_OPEN, {"most": most}).all()
    done: list[tuple[UUID, Sent]] = []
    for line in lines:
        lease = take_job(access, subject, binding, f"export:{line.id}", seconds)
        if lease is None:
            continue
        # No transaction is open while the receiver works.
        try:
            reply = client.post(
                "/lines",
                headers={
                    name: value
                    for name, value in (
                        ("Idempotency-Key", str(line.key)),
                        # What the receiver called it before, and the original of a
                        # reversal. So it can tell whether it still is the same one.
                        ("Receiver-Ref", line.receiver_ref),
                        ("Reverses-Ref", line.reverses_ref),
                    )
                    if value
                },
                json={
                    "kind": line.kind,
                    "category": line.category,
                    "source_ref": line.source_ref,
                    "amount_minor": line.amount_minor,
                    "currency": line.currency,
                    "evidence_ref": line.evidence_ref,
                    "reverses": line.original_key and str(line.original_key),
                },
            )
            if reply.status_code not in (200, 201, 202):
                raise ValueError("No usable answer")
            answer = _ANSWER.validate_json(reply.content)
        except (httpx.HTTPError, ValidationError, ValueError):
            # It may have arrived. The next try has the same key, so it cannot double.
            done.append((line.id, "unknown"))
            continue

        def write(
            conn: Connection,
            line_id: UUID = line.id,
            found: _Accepted | _Other = answer,
        ) -> None:
            conn.execute(
                _ACK,
                dict(
                    operator=scope.operator_id,
                    site=scope.site_id,
                    entity=scope.entity_id,
                    line=line_id,
                    status=found.status,
                    ref=found.receiver_ref,
                    actor=scope.principal_id,
                ),
            )

        # While a delayed line waits, the lease stays. It is tried again when that ends.
        settle = note_job if answer.status == "delayed" else finish_job
        try:
            settle(access, subject, binding, lease, write)
        except (LostLease, ProgrammingError) as error:
            # The database also refuses an answer when the time ends just now.
            if getattr(getattr(error, "orig", None), "sqlstate", "42501") != "42501":
                raise
            # Too late. The worker that has it now gets the same answer.
            done.append((line.id, "unknown"))
        else:
            done.append((line.id, answer.status))
    return tuple(done)
