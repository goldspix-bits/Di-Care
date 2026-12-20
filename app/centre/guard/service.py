"""Server-side transaction boundary for synthetic session commands.

Callers supply an authenticated subject, server binding and trusted database
operation. Perform the session write with the given connection. Never commit
inside the operation or use its result as a permit for a later transaction.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TypeVar
from uuid import UUID

from sqlalchemy import Connection, text

from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction

T = TypeVar("T")


class StartDenied(PermissionError):
    """No confirmed release for this station and revision."""


@dataclass(frozen=True)
class Start:
    station_id: UUID
    loop_id: UUID
    version: int

    def __post_init__(self) -> None:
        for key in (self.station_id, self.loop_id):
            if not isinstance(key, UUID) or key.int == 0:
                raise StartDenied
        if type(self.version) is not int or not 0 < self.version < 2**63:
            raise StartDenied


@dataclass(frozen=True)
class LoopState:
    version: int
    status: str
    policy_id: UUID | None
    released_at: datetime | None
    release_until: datetime | None
    confirmed_version: int | None
    confirmed_at: datetime | None
    confirmed_until: datetime | None

    def require_current(self, request: Start, now: datetime) -> None:
        if not (
            self.version == request.version == self.confirmed_version
            and self.status == "released"
            and self.policy_id is not None
            and self.released_at is not None
            and self.release_until is not None
            and self.confirmed_at is not None
            and self.confirmed_until is not None
            and self.released_at <= self.confirmed_at <= now
            and now < min(self.release_until, self.confirmed_until)
        ):
            raise StartDenied


_LOCK = text("""
    SELECT l.version, l.status, l.policy_id, l.released_at, l.release_until,
           l.confirmed_version, l.confirmed_at, l.confirmed_until
    FROM public.centre_station s
    JOIN public.centre_loop l USING (operator_id, site_id, entity_key, loop_id)
    WHERE s.operator_id = :operator AND s.site_id = :site
      AND s.entity_id IS NOT DISTINCT FROM CAST(:entity AS uuid)
      AND s.station_id = :station AND s.loop_id = :loop
    FOR SHARE OF s, l
""")


def _verify(conn: Connection, state: LoopState, request: Start) -> None:
    # A lock wait can outlive the assignment or either validity window.
    now = conn.scalar(text("SELECT clock_timestamp() WHERE public.scope_active()"))
    if not isinstance(now, datetime):
        raise StartDenied
    state.require_current(request, now)


def start(
    access: Access,
    subject: str,
    binding: Binding,
    request: Start,
    write: Callable[[Connection, Start], T],
) -> T:
    """Serialize a new start against remapping, writer loss and holds.

    Any database or authorization error aborts the command. There is no
    fallback to local, previously checked or client-provided release data.
    """
    access.read(subject, binding, "session.start")
    scope = binding.scope
    with scoped_transaction(access.engine, scope) as conn:
        row = (
            conn.execute(
                _LOCK,
                dict(
                    operator=scope.operator_id,
                    site=scope.site_id,
                    entity=scope.entity_id,
                    station=request.station_id,
                    loop=request.loop_id,
                ),
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise StartDenied
        state = LoopState(**row)
        _verify(conn, state, request)
        result = write(conn, request)
        _verify(conn, state, request)
        return result


def terminate(
    access: Access,
    subject: str,
    binding: Binding,
    write: Callable[[Connection], T],
) -> T:
    """A separately authorized termination has no start or release dependency."""
    access.read(subject, binding, "session.terminate")
    with scoped_transaction(access.engine, binding.scope) as conn:
        return write(conn)
