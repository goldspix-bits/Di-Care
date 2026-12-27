"""Make sure that a report sees everything recorded up to its cutoff.

A row gets its time before its transaction ends. Without this, a report could miss a
row that is older than its cutoff, and show it when it is read again.
"""

from sqlalchemy import Connection, text

from app.identity.scope import Scope

_KEY = "hashtextextended(:key, 0)"
_ADD = text(f"SELECT pg_advisory_xact_lock_shared({_KEY})")
_CLOSE = text(f"SELECT pg_advisory_xact_lock({_KEY})")


def _key(scope: Scope) -> dict[str, str]:
    return {"key": f"report:{scope.operator_id}:{scope.site_id}:{scope.entity_id}"}


def before_adding(conn: Connection, scope: Scope) -> None:
    """Before the first row that a report reads by its time. Writers do not wait here
    for each other."""
    conn.execute(_ADD, _key(scope))


def before_reporting(conn: Connection, scope: Scope) -> None:
    """Wait for everybody who is adding, and take the cutoff in the next statement."""
    conn.execute(_CLOSE, _key(scope))
