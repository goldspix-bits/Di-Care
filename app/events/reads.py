"""Record who read what, before the answer leaves the service."""

from typing import Literal

from sqlalchemy import Engine, text

from app.identity.access import Binding
from app.identity.scope import scoped_transaction

Decision = Literal["allowed", "denied"]
_ADD = text("""
    INSERT INTO public.read_audit
        (operator_id, site_id, entity_id, actor_id, operation, object_ref, decision)
    VALUES (:operator, :site, :entity, :actor, :operation, :object, :decision)
""")


def judge(status: int) -> Decision | None:
    """An answer that shows nothing about the data, such as a bad request, is no read."""
    if status == 200:
        return "allowed"
    return "denied" if status in (403, 404) else None


def record(
    engine: Engine,
    binding: Binding,
    operation: str,
    object_ref: str,
    decision: Decision,
) -> None:
    """Commit one row, or fail. Whoever calls this must then not answer.

    A person whose assignment has ended cannot sign a row. Their denial leaves none,
    and nothing was shown to them.
    """
    scope = binding.scope
    params = dict(
        operator=scope.operator_id,
        site=scope.site_id,
        entity=scope.entity_id,
        actor=scope.principal_id,
        operation=operation,
        object=object_ref[:200],
        decision=decision,
    )
    try:
        with scoped_transaction(engine, scope) as conn:
            conn.execute(_ADD, params)
    except PermissionError:
        if decision == "allowed":
            raise
