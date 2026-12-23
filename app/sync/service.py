"""Accept what a device recorded offline, once, whatever happens in between.

Each event takes three short transactions: save it, carry it out under its own
identifier, and note the outcome. After a stop, the same event sent again
continues where the first one ended.
"""

import json
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Row, text
from sqlalchemy.exc import DataError, IntegrityError

from app.centre.readings.service import record_reading
from app.centre.writer.service import record_hold
from app.events.service import CommandDenied
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt
from app.stock.conflicts.service import submit_claim
from app.sync.contracts import (
    DeviceEvent,
    DeviceRequest,
    DeviceResult,
    EventResult,
    HoldEvent,
    Quarantine,
    QuarantinedEvent,
    ReadingEvent,
    RevokeRequest,
    SyncRequest,
    SyncResult,
    UseEvent,
)

_DEVICE = "SELECT revoked_at FROM public.sync_device WHERE device_id = :device"
_ENROL = text("""
    INSERT INTO public.sync_device
        (operator_id, site_id, entity_id, device_id, key_ref, enrolled_event_id, actor_id)
    VALUES (:operator, :site, :entity, :device, :key_ref, :event, :actor)
    ON CONFLICT DO NOTHING
""")
_REVOKE = text("""
    UPDATE public.sync_device
    SET revoked_at = clock_timestamp(), revoked_event_id = :event
    WHERE device_id = :device
""")
# A device clock may be a little ahead. Later evidence cannot be trusted.
_TIMES = text("""
    SELECT CAST(:at AS timestamptz) > clock_timestamp() + interval '5 minutes' AS ahead,
           public.covered_at(:at) AS covered
""")
_SAVE = text("""
    INSERT INTO public.sync_result
        (operator_id, site_id, entity_id, device_id, sequence, event_id, recorded_by,
         occurred_at, body, body_hash, actor_id, status, reason, settled_at)
    VALUES (:operator, :site, :entity, :device, :sequence, :event, :person, :at,
            CAST(:body AS jsonb), :hash, :actor, :status, :reason,
            CASE WHEN :status = 'received' THEN NULL ELSE clock_timestamp() END)
    ON CONFLICT DO NOTHING
""")
_SAVED = text("""
    SELECT body_hash, recorded_by, status, reason FROM public.sync_result
    WHERE device_id = :device AND sequence = :sequence
""")
_SETTLE = text("""
    UPDATE public.sync_result
    SET status = :status, reason = :reason, settled_at = clock_timestamp()
    WHERE device_id = :device AND sequence = :sequence AND status = 'received'
""")
_QUARANTINED = text("""
    SELECT device_id, sequence, event_id, body ->> 'kind' AS kind, recorded_by,
           occurred_at, received_at, reason
    FROM public.sync_result WHERE status = 'quarantined'
    ORDER BY received_at, device_id, sequence LIMIT 200
""")
_OPEN = text("""
    SELECT count(*) FILTER (WHERE status = 'quarantined') AS total,
           count(*) FILTER (WHERE status = 'received') AS waiting,
           min(received_at) AS oldest
    FROM public.sync_result WHERE status IN ('received', 'quarantined')
""")


@dataclass(frozen=True)
class Changed:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: DeviceResult
    created: bool


def _change(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    device_id: UUID,
    event_type: str,
    request: DeviceRequest | RevokeRequest,
) -> Changed:
    scope = binding.scope

    def write(conn: Connection) -> None:
        given = {"device": device_id, "event": key}
        if isinstance(request, DeviceRequest):
            added = conn.execute(
                _ENROL,
                dict(
                    **given,
                    operator=scope.operator_id,
                    site=scope.site_id,
                    entity=scope.entity_id,
                    actor=scope.principal_id,
                    key_ref=request.key_ref,
                ),
            )
            if added.rowcount != 1:
                raise Refused(409, "already_enrolled")
            return
        # Waits for events that are being saved. Every later one sees the change.
        row = conn.execute(text(_DEVICE + " FOR UPDATE"), given).one_or_none()
        if row is None:
            raise Refused(404, "unknown_device")
        if row.revoked_at is not None:
            raise Refused(409, "already_revoked")
        conn.execute(_REVOKE, given)

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        event_type,
        request.occurred_at,
        {"device_id": str(device_id), **request.model_dump(mode="json")},
        write,
    )
    result = DeviceResult(receipt=to_receipt(receipt), device_id=device_id)
    return Changed(result, created)


def enrol_device(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    device_id: UUID,
    request: DeviceRequest,
) -> Changed:
    access.read(subject, binding, "device.enrol")
    return _change(access, subject, binding, key, device_id, "device.enrolled", request)


def revoke_device(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    device_id: UUID,
    request: RevokeRequest,
) -> Changed:
    access.read(subject, binding, "device.revoke")
    return _change(access, subject, binding, key, device_id, "device.revoked", request)


def _moment(event: DeviceEvent) -> datetime:
    body = event.body
    if isinstance(body, UseEvent):
        return body.request.occurred_at
    if isinstance(body, ReadingEvent):
        return body.request.captured_at
    return body.request.observed_at


def _doubt(
    conn: Connection, binding: Binding, event: DeviceEvent, revoked: bool
) -> str | None:
    """Why the event is only kept as evidence."""
    if revoked:
        return "device_revoked"
    if isinstance(event.body, HoldEvent):
        # It can only stop a loop, so it counts whoever is signed in by now.
        return None
    if event.recorded_by != binding.scope.principal_id:
        return "other_person"
    times = conn.execute(_TIMES, {"at": _moment(event)}).one()
    if times.ahead:
        return "clock_ahead"
    return None if times.covered else "no_cover"


def _receive(
    access: Access, binding: Binding, device_id: UUID, event: DeviceEvent
) -> Row[Any] | EventResult:
    """Save the event, or find it. Whatever came first under a sequence stays."""
    scope = binding.scope
    content = event.model_dump(mode="json")
    encoded = json.dumps(content, sort_keys=True, separators=(",", ":"))
    checksum = sha256(encoded.encode()).hexdigest()
    place = {"device": device_id, "sequence": event.sequence}
    with scoped_transaction(access.engine, scope) as conn:
        device = conn.execute(text(_DEVICE + " FOR SHARE"), place).one_or_none()
        if device is None:
            raise Refused(404, "unknown_device")
        reason = _doubt(conn, binding, event, device.revoked_at is not None)
        conn.execute(
            _SAVE,
            dict(
                **place,
                operator=scope.operator_id,
                site=scope.site_id,
                entity=scope.entity_id,
                actor=scope.principal_id,
                event=event.event_id,
                person=event.recorded_by,
                at=_moment(event),
                body=json.dumps(content["body"]),
                hash=checksum,
                status="received" if reason is None else "quarantined",
                reason=reason,
            ),
        )
        row = conn.execute(_SAVED, place).one_or_none()
    if row is not None and row.body_hash == checksum:
        return row
    return EventResult(
        sequence=event.sequence,
        event_id=event.event_id,
        status="conflict",
        reason="event_conflict" if row is None else "sequence_conflict",
    )


def _run(
    access: Access, subject: str, binding: Binding, event: DeviceEvent
) -> tuple[str, str | None]:
    """Carry it out under its own identifier, so that a repeat has no second effect."""
    body, key = event.body, event.event_id
    try:
        if isinstance(body, UseEvent):
            claim = submit_claim(
                access, subject, binding, key, body.session_id, body.request
            ).result
            return claim.decision, claim.reason
        if isinstance(body, ReadingEvent):
            record_reading(access, subject, binding, key, body.request)
        else:
            record_hold(access, subject, binding, key, body.loop_id, body.request)
    except Refused as refusal:
        return "quarantined", refusal.code
    except CommandDenied:
        # Somebody else used this identifier for a command.
        return "quarantined", "command_conflict"
    except (DataError, IntegrityError):
        # One impossible event must not keep all later ones on the device.
        return "quarantined", "not_storable"
    return "accepted", None


def _settle(
    access: Access,
    binding: Binding,
    device_id: UUID,
    sequence: int,
    outcome: tuple[str, str | None],
) -> Row[Any]:
    status, reason = outcome
    place = {"device": device_id, "sequence": sequence}
    with scoped_transaction(access.engine, binding.scope) as conn:
        conn.execute(_SETTLE, dict(**place, status=status, reason=reason))
        return conn.execute(_SAVED, place).one()


def sync(
    access: Access,
    subject: str,
    binding: Binding,
    device_id: UUID,
    request: SyncRequest,
) -> SyncResult:
    access.read(subject, binding, "device.sync")
    for event in request.events:
        body = event.body
        if isinstance(body, HoldEvent) and body.request.device_id != device_id:
            raise Refused(422, "other_device", ("device_id",))
    results = []
    for event in request.events:
        row = _receive(access, binding, device_id, event)
        if isinstance(row, EventResult):
            results.append(row)
            continue
        status, reason = row.status, row.reason
        if status == "received":
            if (
                isinstance(event.body, HoldEvent)
                or row.recorded_by == binding.scope.principal_id
            ):
                outcome = _run(access, subject, binding, event)
                row = _settle(access, binding, device_id, event.sequence, outcome)
                status, reason = row.status, row.reason
            else:
                # Only the person who recorded it can finish what was interrupted.
                status, reason = "retry", "other_person"
        results.append(
            EventResult(
                sequence=event.sequence,
                event_id=event.event_id,
                status=status,
                reason=reason,
            )
        )
    return SyncResult(results=tuple(results))


def read_quarantine(access: Access, subject: str, binding: Binding) -> Quarantine:
    """The oldest 200 events that need a person, and how much waits in all."""
    access.read(subject, binding, "sync.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        rows = conn.execute(_QUARANTINED).mappings().all()
        counted = conn.execute(_OPEN).one()
    return Quarantine(
        events=tuple(QuarantinedEvent(**row) for row in rows),
        total=counted.total,
        waiting=counted.waiting,
        oldest_received_at=counted.oldest,
    )
