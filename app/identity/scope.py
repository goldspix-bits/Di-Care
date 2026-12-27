"""Database boundary for trusted, server-selected assignments.

Use a dedicated, unprivileged engine. A scope is neither proof of authentication
nor permission to perform an action. Never expose this connection or its
transaction-local settings to clients or accept arbitrary SQL from them.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Connection, Engine, text


@dataclass(frozen=True)
class Scope:
    operator_id: UUID
    principal_id: UUID
    site_id: UUID
    entity_id: UUID | None
    assignment_id: UUID

    def __post_init__(self) -> None:
        for name, value in vars(self).items():
            if name == "entity_id" and value is None:
                continue
            if not isinstance(value, UUID) or value.int == 0:
                raise ValueError(f"Invalid {name}")


@contextmanager
def scoped_transaction(
    engine: Engine, scope: Scope, *, one_moment: bool = False
) -> Iterator[Connection]:
    """Open one READ COMMITTED transaction. Recheck the grant on every statement.

    With `one_moment`, every statement sees the same moment, so that figures from
    several of them belong together. Only read in it, and keep it short: it does not
    notice a grant that ends meanwhile.
    """
    if engine.dialect.name != "postgresql":
        raise PermissionError("PostgreSQL row security required")
    with engine.connect() as conn:
        conn.execution_options(
            isolation_level="REPEATABLE READ" if one_moment else "READ COMMITTED",
            postgresql_readonly=one_moment,
        )
        with conn.begin():
            if not conn.scalar(
                text("""
                SELECT row_security_active('public.site'::regclass)
                   AND NOT pg_has_role(relowner, 'MEMBER')
                FROM pg_class WHERE oid = 'public.site'::regclass
                """)
            ):
                raise PermissionError("Unprivileged runtime role required")
            conn.execute(
                text("""
                SELECT set_config('care.operator_id', :operator_id, true),
                       set_config('care.principal_id', :principal_id, true),
                       set_config('care.site_id', :site_id, true),
                       set_config('care.entity_id', :entity_id, true),
                       set_config('care.assignment_id', :assignment_id, true)
                """),
                {
                    k: str(v) if v is not None else "site"
                    for k, v in vars(scope).items()
                },
            )
            if not conn.scalar(text("SELECT public.scope_active()")):
                raise PermissionError("No active assignment")
            yield conn
