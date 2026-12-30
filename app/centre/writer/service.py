"""Durable loop holds, and the lease of the device that writes for a loop.

The database refuses a start on a held loop or without a current lease. Nothing
here can release a loop.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.centre.guard.service import LoopState, Readiness, combine
from app.centre.writer.contracts import (
    ContactRequest,
    ContactResult,
    HoldRequest,
    HoldResult,
)
from app.events.service import CommandDenied, read_saved
from app.identity.access import Access, Binding
from app.identity.scope import Scope, scoped_transaction
from app.sessions.contracts import CommandReceipt
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command

# Exclusive, so that a start waits for the result or finishes first.
_LOCK = text("""
    SELECT version, status, policy_id, released_at, release_until,
           confirmed_version, confirmed_at, confirmed_until
    FROM public.centre_loop
    WHERE operator_id = :operator AND site_id = :site
      AND entity_id IS NOT DISTINCT FROM CAST(:entity AS uuid) AND loop_id = :loop
    FOR UPDATE
""")
_HOLD = text("""
    INSERT INTO public.loop_hold
        (operator_id, site_id, entity_id, id, loop_id, policy_version, actor_id)
    VALUES (:operator, :site, :entity, :event, :loop, :policy, :actor)
""")
_WRITER = text("""
    SELECT device_id, sequence FROM public.writer_contact WHERE loop_id = :loop
    FOR UPDATE
""")
# The database compares these since revision 0049.
_SHOW = text("""
    SELECT set_config('care.writer_echo', :echo, true),
           set_config('care.writer_proof', :proof, true)
""")
_RECORDER = text("""
    SELECT set_config('care.hold_recorder', :person, true),
           set_config('care.hold_also', :also, true)
""")
_REFUSED = {"DC094": "writer_not_proven", "DC095": "device_revoked"}
_REPORT = text("""
    UPDATE public.writer_contact SET sequence = :sequence, pending = :pending
    WHERE loop_id = :loop RETURNING lease_until, last_seen_at
""")
_RELEASED = text("""
    SELECT id FROM public.loop_hold
    WHERE loop_id = :loop AND id = ANY(:holds) AND release_event_id IS NOT NULL
""")
_BLOCKS = text("""
    SELECT loop_id, 'held' AS state FROM public.loop_hold WHERE release_event_id IS NULL
    UNION ALL
    SELECT loop_id, 'unknown' FROM public.writer_contact
    WHERE (lease_until > coalesce(CAST(:at AS timestamptz), clock_timestamp()))
        IS NOT TRUE
    UNION ALL
    SELECT loop_id, 'stale' FROM public.centre_loop
    WHERE NOT public.loop_checks_current(operator_id, site_id, entity_key, loop_id)
""")
# When the contact of its device, or the reading for one of its checks, is too old.
_ENDS = text("""
    SELECT loop_id, min(ends_at) AS ends_at FROM (
        -- Without a lease yet, nothing says how long the answer holds.
        SELECT loop_id, coalesce(lease_until, clock_timestamp()) AS ends_at
        FROM public.writer_contact
        UNION ALL
        SELECT c.loop_id, (
            SELECT r.captured_at FROM public.asset_reading r
            JOIN public.asset_meter m ON m.id = r.meter_id
            WHERE m.loop_id = c.loop_id AND m.kind = c.kind
            ORDER BY r.received_at DESC LIMIT 1
        ) + c.max_age_minutes * interval '1 minute'
        FROM public.loop_check c WHERE c.revision = (
            SELECT max(p.revision) FROM public.loop_policy p
            WHERE p.loop_id = c.loop_id)
    ) known
    WHERE ends_at > coalesce(CAST(:after AS timestamptz), '-infinity') GROUP BY loop_id
""")
# What a hold says about its readers. It can grow, and it changes no hold.
_NAMES = {"recorded_by", "also_recorded_by"}
_READER = text("SELECT public.name_hold_reader(:hold, :person)")
_STRENGTH: dict[Readiness, int] = {"held": 3, "unknown": 2, "stale": 1, "released": 0}


@dataclass(frozen=True)
class Held:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: HoldResult
    created: bool


def blocks(conn: Connection, at: datetime | None = None) -> dict[UUID, Readiness]:
    """Loops in this scope that cannot start, `at` that time or now, and the strongest
    reason."""
    found: dict[UUID, Readiness] = {}
    for row in conn.execute(_BLOCKS, {"at": at}):
        if _STRENGTH[row.state] > _STRENGTH[found.get(row.loop_id, "released")]:
            found[row.loop_id] = row.state
    return found


def ends(conn: Connection, after: datetime | None = None) -> dict[UUID, datetime]:
    """When each loop in this scope first needs its device or a reading again."""
    found = conn.execute(_ENDS, {"after": after})
    return {row.loop_id: row.ends_at for row in found}


def _lock(conn: Connection, scope: Scope, loop_id: UUID) -> LoopState:
    row = (
        conn.execute(
            _LOCK,
            dict(
                operator=scope.operator_id,
                site=scope.site_id,
                entity=scope.entity_id,
                loop=loop_id,
            ),
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise Refused(404, "unknown_loop")
    return LoopState(**row)


def hold_content(loop_id: UUID, request: HoldRequest) -> dict[str, Any]:
    return {"loop_id": str(loop_id), **request.model_dump(mode="json")}


def of_centre(request: HoldRequest, scope: Scope) -> bool:
    centre = request.centre
    return centre is None or (
        (centre.operator_id, centre.site_id, centre.entity_id)
        == (scope.operator_id, scope.site_id, scope.entity_id)
    )


def same_hold(one: dict[str, Any], other: dict[str, Any]) -> bool:
    """Whether another request for a saved hold only names more: its readers, or the
    centre, which devices did not name at first. The caller checks that centre."""
    more = _NAMES if one.get("centre") else _NAMES | {"centre"}
    left, right = ({k: v for k, v in x.items() if k not in more} for x in (one, other))
    return left == right


def _held_before(
    access: Access,
    scope: Scope,
    key: UUID,
    at: datetime,
    content: dict[str, Any],
) -> CommandReceipt | None:
    with scoped_transaction(access.engine, scope) as conn:
        saved = read_saved(conn, key)
        accepted = conn.scalar(
            text("""
                -- Only its author sees the receipt. Others get the time of the event.
                SELECT coalesce((SELECT c.accepted_at FROM public.command_receipt c
                                 WHERE (c.operator_id, c.event_id)
                                       = (h.operator_id, h.id)), o.received_at)
                FROM public.loop_hold h
                JOIN public.observation o
                  ON (o.operator_id, o.event_id) = (h.operator_id, h.id)
                WHERE h.id = :key
            """),
            {"key": key},
        )
        if saved is None or accepted is None or saved[:2] != ("loop.held", at):
            return None
        # Another reader makes no other hold. The release has to know every name.
        if not same_hold(saved[2], content):
            return None
    return CommandReceipt(event_id=key, accepted_at=accepted)


def record_hold(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    loop_id: UUID,
    request: HoldRequest,
    recorded_by: UUID | None = None,
    before: Callable[[Connection], None] | None = None,
    readers: frozenset[UUID] = frozenset(),
) -> Held:
    """Any device may report a hold. The key is the identifier it saved locally.

    `readers` are others whom the device named. None of them can release it.
    """
    access.read(subject, binding, "loop.hold")
    scope = binding.scope
    if not of_centre(request, scope):
        raise Refused(409, "other_centre", ("centre",))
    person = request.recorded_by or recorded_by
    # A wrong name never keeps a hold out. If two are named, neither may release it.
    also = recorded_by if recorded_by != person else None
    named = {person, also, request.also_recorded_by, *readers} - {None}

    def write(conn: Connection) -> None:
        if before is not None:
            before(conn)
        _lock(conn, scope, loop_id)
        conn.execute(_RECORDER, {"person": str(person or ""), "also": str(also or "")})
        conn.execute(
            _HOLD,
            dict(
                operator=scope.operator_id,
                site=scope.site_id,
                entity=scope.entity_id,
                event=key,
                loop=loop_id,
                policy=request.policy_version,
                actor=scope.principal_id,
            ),
        )
        for name in named - {person, also}:
            conn.execute(_READER, {"hold": key, "person": name})

    def name_readers() -> None:
        with scoped_transaction(access.engine, scope) as conn:
            for name in named:
                conn.execute(_READER, {"hold": key, "person": name})

    content = hold_content(loop_id, request)
    try:
        receipt, created = run_command(
            access,
            subject,
            binding,
            key,
            "loop.held",
            request.observed_at,
            content,
            write,
        )
    except (CommandDenied, Refused) as refusal:
        if isinstance(refusal, Refused) and refusal.code != "command_conflict":
            raise
        # The answer may have been lost, before the device named its centre and the
        # reader, or while somebody else was signed in. The same hold is held already.
        found = _held_before(access, scope, key, request.observed_at, content)
        if found is None:
            raise
        name_readers()
        return Held(HoldResult(receipt=found, hold_id=key, loop_id=loop_id), False)
    if not created:
        name_readers()
    return Held(
        HoldResult(
            receipt=CommandReceipt(
                event_id=receipt.event_id, accepted_at=receipt.accepted_at
            ),
            hold_id=receipt.event_id,
            loop_id=loop_id,
        ),
        created,
    )


def renew_contact(
    access: Access,
    subject: str,
    binding: Binding,
    loop_id: UUID,
    request: ContactRequest,
) -> ContactResult:
    """Renew the writer's lease, or end it when events still wait on the device."""
    access.read(subject, binding, "loop.contact")
    with scoped_transaction(access.engine, binding.scope) as conn:
        state = _lock(conn, binding.scope, loop_id)
        writer = conn.execute(_WRITER, {"loop": loop_id}).one_or_none()
        if writer is None or writer.device_id != request.device_id:
            raise Refused(409, "writer_not_designated")
        if request.sequence <= writer.sequence:
            raise Refused(409, "stale_contact")
        echo = request.last_contact
        conn.execute(
            _SHOW,
            dict(echo=echo.isoformat() if echo else "", proof=request.proof or ""),
        )
        try:
            noted = conn.execute(
                _REPORT,
                dict(sequence=request.sequence, pending=request.pending, loop=loop_id),
            ).one_or_none()
        except DBAPIError as exc:
            code = _REFUSED.get(getattr(exc.orig, "sqlstate", None) or "")
            if code is None:
                raise
            raise Refused(409, code) from exc
        if noted is None:  # The assignment ended while this waited.
            raise PermissionError
        released = set(
            conn.scalars(_RELEASED, dict(loop=loop_id, holds=list(request.holds)))
        )
        blocked = blocks(conn).get(loop_id)
        now = conn.scalar(text("SELECT clock_timestamp() WHERE public.scope_active()"))
        if now is None:
            raise PermissionError
        return ContactResult(
            loop_id=loop_id,
            loop_version=state.version,
            readiness=combine(state.readiness(now), blocked),
            checked_at=now,
            lease_until=noted.lease_until,
            contact_at=noted.last_seen_at,
            released=tuple(hold for hold in request.holds if hold in released),
        )
