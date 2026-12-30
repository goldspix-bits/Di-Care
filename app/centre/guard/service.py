"""Server-side transaction boundary for synthetic session commands.

Callers supply an authenticated subject, server binding and trusted database
operation. Perform the session write with the given connection. Never commit
inside the operation or use its result as a permit for a later transaction.
"""

from collections.abc import Callable, Container, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, TypeAlias, TypeVar
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.identity.access import Access, Binding
from app.identity.scope import Scope, scoped_transaction

T = TypeVar("T")
Readiness: TypeAlias = Literal["released", "held", "stale", "unknown"]


class StartDenied(PermissionError):
    """No confirmed release for this station and revision."""

    def __init__(self, readiness: Readiness = "unknown") -> None:
        super().__init__(readiness)
        self.readiness = readiness


class StationOut(StartDenied):
    """The station itself is out of service, whatever its loop says."""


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

    def readiness(self, now: datetime) -> Readiness:
        if self.status == "held":
            return "held"
        if (
            self.status != "released"
            or self.policy_id is None
            or self.released_at is None
            or self.release_until is None
            or self.confirmed_version is None
            or self.confirmed_at is None
            or self.confirmed_until is None
        ):
            return "unknown"
        if (
            self.version == self.confirmed_version
            and self.released_at <= self.confirmed_at <= now
            and now < min(self.release_until, self.confirmed_until)
        ):
            return "released"
        return "stale"

    def seconds_left(
        self, readiness: Readiness, now: datetime, ends_at: datetime | None
    ) -> int | None:
        """How long a released loop stays so without anything new."""
        if (
            readiness != "released"
            or not self.release_until
            or not self.confirmed_until
        ):
            return None
        end = min(
            self.release_until, self.confirmed_until, ends_at or self.release_until
        )
        return max(0, int((end - now).total_seconds()))

    def require_current(self, request: Start, now: datetime) -> None:
        readiness = self.readiness(now)
        if readiness != "released":
            raise StartDenied(readiness)
        if self.version != request.version:
            raise StartDenied("stale")


def combine(loop: Readiness, blocked: Readiness | None) -> Readiness:
    """A hold, lost contact or a bad check only ever takes readiness away."""
    if blocked is None or loop == "held" or (blocked == "stale" and loop != "released"):
        return loop
    return blocked


@dataclass(frozen=True)
class Station:
    station_id: UUID
    loop_id: UUID
    loop_version: int
    readiness: Readiness
    out_of_service: bool = False
    ready_for_seconds: int | None = None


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


_BLOCKED: dict[str, Readiness] = {
    "DC001": "held",
    "DC002": "unknown",
    "DC004": "stale",
}


def _verify(conn: Connection, state: LoopState, request: Start) -> None:
    # A lock wait can outlive the assignment or either validity window.
    now = conn.scalar(text("SELECT clock_timestamp() WHERE public.scope_active()"))
    if not isinstance(now, datetime):
        raise StartDenied
    state.require_current(request, now)


def start_within(
    conn: Connection, scope: Scope, request: Start, write: Callable[[Connection], T]
) -> T:
    """Guard a write in the caller's scoped transaction. Authorize the start first."""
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
    try:
        result = write(conn)
    except DBAPIError as exc:
        # The database checks holds, writer contact and readings itself.
        code = getattr(exc.orig, "sqlstate", None)
        if code == "DC003":
            raise StationOut from exc
        if code in _BLOCKED:
            raise StartDenied(_BLOCKED[code]) from exc
        raise
    _verify(conn, state, request)
    return result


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
    with scoped_transaction(access.engine, binding.scope) as conn:
        return start_within(
            conn, binding.scope, request, lambda current: write(current, request)
        )


def stations(
    access: Access,
    subject: str,
    binding: Binding,
    blocks: Callable[[Connection], Mapping[UUID, Readiness]] | None = None,
    faulty: Callable[[Connection], Container[UUID]] | None = None,
    ends: Callable[[Connection], Mapping[UUID, datetime]] | None = None,
) -> list[Station]:
    """Describe readiness for display. Only a guarded start can rely on it."""
    access.read(subject, binding, "station.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        rows = conn.execute(
            text("""
                SELECT s.station_id, s.loop_id, l.version, l.status, l.policy_id,
                       l.released_at, l.release_until, l.confirmed_version,
                       l.confirmed_at, l.confirmed_until, clock_timestamp() AS now
                FROM public.centre_station s
                JOIN public.centre_loop l USING (operator_id, site_id, entity_key, loop_id)
                ORDER BY s.station_id
            """)
        ).mappings()
        found = rows.all()
        # First, because what ends in between has to be seen as a reason.
        until = {} if ends is None else ends(conn)
        blocked = {} if blocks is None else blocks(conn)
        out: Container[UUID] = () if faulty is None else faulty(conn)
        result = []
        for row in found:
            facts = dict(row)
            station, loop, now = (
                facts.pop(k) for k in ("station_id", "loop_id", "now")
            )
            state = LoopState(**facts)
            readiness = combine(state.readiness(now), blocked.get(loop))
            result.append(
                Station(
                    station,
                    loop,
                    state.version,
                    readiness,
                    station in out,
                    state.seconds_left(readiness, now, until.get(loop)),
                )
            )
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
