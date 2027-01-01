"""Accept what a device recorded offline, once, whatever happens in between.

Each event takes three short transactions: save it, carry it out under its own
identifier, and note the outcome. After a stop, the same event sent again
continues where the first one ended.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Row, text
from sqlalchemy.exc import DataError, IntegrityError

from app.centre.readings.service import record_reading
from app.centre.writer.service import hold_content, of_centre, record_hold, same_hold
from app.events.service import CommandDenied, read_saved
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.sessions.contracts import CommandReceipt
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt
from app.stock.availability.service import exact
from app.stock.conflicts.service import claim_content, submit_claim
from app.stock.issue.service import load_kits, load_lots, load_serials
from app.sync.contracts import (
    CopiedBooking,
    CopiedMeter,
    DeviceEvent,
    DeviceList,
    DeviceRequest,
    DeviceResult,
    DeviceView,
    EventResult,
    HoldEvent,
    Quarantine,
    QuarantinedEvent,
    ReadingEvent,
    RevokeRequest,
    RunningSession,
    SyncRequest,
    SyncResult,
    UseEvent,
    WorkingCopy,
)

# More than one centre has in use. A copy must stay small enough to refresh often.
MAX_COPY = 1000
MAX_DEVICES = 200
_RUNNING = text("""
    SELECT s.id AS session_id, s.version, r.payload->>'source_booking_id'
               AS source_booking_id,
           r.payload->>'service_date' AS service_date,
           r.payload->>'patient_ref' AS patient_ref, s.patient_ref AS patient_id,
           s.station_id, s.operator_id, s.batch_id, s.line,
           (SELECT e.observed_at FROM public.session_event e
            WHERE (e.operator_id, e.session_id) = (s.operator_id, s.id)
              AND e.kind = 'started') AS started_at
    FROM public.care_session s
    JOIN public.import_row r ON (r.operator_id, r.batch_id, r.line)
         = (s.operator_id, s.batch_id, s.line)
    WHERE s.state = 'started' AND CAST(:scanned AS boolean) = EXISTS (
        SELECT FROM public.serial_use u
        WHERE (u.operator_id, u.session_id) = (s.operator_id, s.id))
    ORDER BY r.payload->>'source_booking_id' COLLATE "C", s.id LIMIT :limit
""")
_BOOKED = text("""
    SELECT s.id AS session_id, r.payload->>'source_booking_id' AS source_booking_id,
           r.payload->>'service_date' AS service_date,
           r.payload->>'shift_code' AS shift_code,
           r.payload->>'patient_ref' AS patient_ref, s.patient_ref AS patient_id,
           s.operator_id, s.batch_id, s.line
    FROM public.care_session s
    JOIN public.site p ON (p.operator_id, p.id) = (s.operator_id, s.site_id)
    JOIN public.import_row r ON (r.operator_id, r.batch_id, r.line)
         = (s.operator_id, s.batch_id, s.line)
    WHERE s.state = 'draft'
      AND CAST(r.payload->>'service_date' AS date)
          BETWEEN timezone(p.timezone, now())::date - 1
              AND timezone(p.timezone, now())::date + 2
    ORDER BY r.payload->>'service_date', r.payload->>'shift_code' COLLATE "C",
             r.payload->>'source_booking_id' COLLATE "C", s.id LIMIT :limit
""")
_COPIED_METERS = text("""
    SELECT m.id AS meter_id, m.kind, m.unit, m.loop_id, c.maximum,
           (SELECT h.id FROM public.loop_hold h
            WHERE (h.operator_id, h.site_id, h.entity_key, h.loop_id)
                  = (m.operator_id, m.site_id, m.entity_key, m.loop_id)
            ORDER BY h.opened_at DESC, h.id DESC LIMIT 1) AS last_hold_id
    FROM public.asset_meter m
    LEFT JOIN LATERAL (
        SELECT p.revision FROM public.loop_policy p
        WHERE (p.operator_id, p.site_id, p.entity_key, p.loop_id)
              = (m.operator_id, m.site_id, m.entity_key, m.loop_id)
        ORDER BY p.revision DESC LIMIT 1
    ) p ON true
    LEFT JOIN public.loop_check c
      ON (c.operator_id, c.site_id, c.entity_key, c.loop_id, c.revision, c.kind)
         = (m.operator_id, m.site_id, m.entity_key, m.loop_id, p.revision, m.kind)
     -- A limit in another unit says nothing about this meter.
     AND c.unit = m.unit
    ORDER BY m.kind, m.id LIMIT :limit
""")
# A copy that was refused although its first request counts. Then nobody has to look.
_COUNTS = """EXISTS (
    SELECT FROM public.observation o
    WHERE (o.operator_id, o.event_id, o.actor_id, o.occurred_at)
          = (r.operator_id, r.event_id, r.recorded_by, r.occurred_at)
      AND CASE o.event_type
          WHEN 'reading.recorded' THEN r.body->>'kind' = 'reading'
              AND o.payload = r.body->'request'
          WHEN 'session.use_recorded' THEN r.body->>'kind' = 'use'
              AND o.payload - 'version' = (r.body->'request') - 'occurred_at'
                  || jsonb_build_object('session_id', r.body->'session_id')
          ELSE false END)"""
_DEVICES = text(f"""
    SELECT d.device_id, o.received_at AS enrolled_at, d.actor_id AS enrolled_by,
           d.revoked_at, e.last_received_at, e.quarantined
    FROM public.sync_device d
    -- A receipt is only for its author, but every manager has to find a lost tablet.
    JOIN public.observation o
      ON (o.operator_id, o.event_id) = (d.operator_id, d.enrolled_event_id)
    CROSS JOIN LATERAL (
        SELECT max(received_at) AS last_received_at,
               count(*) FILTER (WHERE status = 'quarantined' AND NOT {_COUNTS})
                   AS quarantined
        FROM public.sync_result r
        WHERE (r.operator_id, r.device_id) = (d.operator_id, d.device_id)
    ) e
    ORDER BY d.revoked_at IS NOT NULL, o.received_at DESC, d.device_id LIMIT :limit
""")
_DEVICE = "SELECT revoked_at FROM public.sync_device WHERE device_id = :device"
_AUTHOR = text("SELECT actor_id FROM public.observation WHERE event_id = :event")
_ARRIVED = text("SELECT received_at FROM public.observation WHERE event_id = :event")
_ENROL = text("""
    INSERT INTO public.sync_device
        (operator_id, site_id, entity_id, device_id, key_ref, enrolled_event_id, actor_id)
    VALUES (:operator, :site, :entity, :device, :key_ref, :event, :actor)
    ON CONFLICT DO NOTHING
""")
# The database keeps it with the device.
_PROOF = text("SELECT set_config('care.device_proof_hash', :hash, true)")
_PROVEN = text("SELECT public.device_proven(:device, :proof)")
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
    SELECT event_id, body, body_hash, recorded_by, status, reason
    FROM public.sync_result
    WHERE device_id = :device AND sequence = :sequence
""")
_WAITING = text("""
    SELECT s.status, d.revoked_at FROM public.sync_result s
    JOIN public.sync_device d
      ON (d.operator_id, d.device_id) = (s.operator_id, s.device_id)
    WHERE s.device_id = :device AND s.sequence = :sequence
    FOR UPDATE OF s FOR SHARE OF d
""")
_SETTLE = text("""
    UPDATE public.sync_result
    SET status = :status, reason = :reason, settled_at = clock_timestamp()
    WHERE device_id = :device AND sequence = :sequence AND status = 'received'
""")
# Waits for a request with this number that is just being saved. It is undone at once.
_SAVING = text("""
    INSERT INTO public.command_receipt
        (operator_id, site_id, entity_id, actor_id, command_key, request_hash, event_id)
    VALUES (:operator, :site, :entity, :actor, :event, decode(:hash, 'hex'), :event)
    ON CONFLICT DO NOTHING
""")
# What one event did, whoever carried it out.
_EFFECTS = {
    "use": text("""
        SELECT decision, reason FROM public.serial_claim
        WHERE event_id = :event AND session_id = :target"""),
    "reading": text("""
        SELECT 'accepted' AS decision, NULL AS reason FROM public.asset_reading
        WHERE id = :event AND meter_id = :target"""),
    "hold": text("""
        SELECT 'accepted' AS decision, NULL AS reason FROM public.loop_hold
        WHERE id = :event AND loop_id = :target"""),
}
_QUARANTINED = text(f"""
    SELECT device_id, sequence, event_id, body ->> 'kind' AS kind, recorded_by,
           occurred_at, received_at, reason
    FROM public.sync_result r WHERE status = 'quarantined' AND NOT {_COUNTS}
    ORDER BY received_at, device_id, sequence LIMIT 200
""")
_OPEN = text(f"""
    SELECT count(*) FILTER (WHERE status = 'quarantined') AS total,
           count(*) FILTER (WHERE status = 'received') AS waiting,
           min(received_at) AS oldest
    FROM public.sync_result r WHERE status = 'received'
       OR status = 'quarantined' AND NOT {_COUNTS}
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
            conn.execute(_PROOF, {"hash": request.proof_hash or ""})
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
        {
            "device_id": str(device_id),
            **request.model_dump(mode="json", exclude_none=True),
        },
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
    if request.proof_hash is None:
        # Only a device from before this rule can be without one.
        raise Refused(422, "proof_required", ("proof_hash",))
    try:
        return _change(
            access, subject, binding, key, device_id, "device.enrolled", request
        )
    except Refused as refusal:
        if refusal.code != "command_conflict":
            raise
        # The answer was lost before devices had a proof. The same request, with one, is
        # that enrolment. The proof is registered with the first look, as for others.
        content = request.model_dump(mode="json", exclude={"proof_hash"})
        with scoped_transaction(access.engine, binding.scope) as conn:
            saved = read_saved(conn, key)
            if saved != (
                "device.enrolled",
                request.occurred_at,
                {"device_id": str(device_id), **content},
            ):
                raise
            at = conn.scalar(_ARRIVED, {"event": key})
        receipt = CommandReceipt(event_id=key, accepted_at=at)
        return Changed(DeviceResult(receipt=receipt, device_id=device_id), False)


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


def _names_more(
    row: Row[Any], event: DeviceEvent, body: dict[str, Any], binding: Binding
) -> bool:
    """A hold can name another reader when it is sent again, or its centre at last."""
    return (
        isinstance(event.body, HoldEvent)
        and of_centre(event.body.request, binding.scope)
        and row.event_id == event.event_id
        and row.body["kind"] == "hold"
        and row.body["loop_id"] == body["loop_id"]
        and same_hold(row.body["request"], body["request"])
    )


def _stored(row: Row[Any], event: DeviceEvent) -> DeviceEvent:
    """What was saved first. Only a hold can differ, see `same_hold`."""
    if not isinstance(event.body, HoldEvent):
        return event
    return event.model_copy(
        update={
            "recorded_by": row.recorded_by,
            "body": HoldEvent.model_validate(row.body),
        }
    )


def _readers(event: DeviceEvent) -> frozenset[UUID]:
    if not isinstance(event.body, HoldEvent):
        return frozenset()
    request = event.body.request
    names = (event.recorded_by, request.recorded_by, request.also_recorded_by)
    return frozenset(name for name in names if name is not None)


def _own(event: DeviceEvent, person: UUID) -> bool:
    """Whether its first request can have gone out online, signed in as this person."""
    return event.recorded_by == person and not isinstance(event.body, HoldEvent)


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
        # Its first request can have arrived, and only the answer was lost. Then this
        # copy of it takes the outcome of that one, whatever is doubtful about the copy.
        if reason is not None and _own(event, scope.principal_id):
            saving = conn.begin_nested()
            conn.execute(
                _SAVING,
                dict(
                    operator=scope.operator_id,
                    site=scope.site_id,
                    entity=scope.entity_id,
                    actor=scope.principal_id,
                    event=event.event_id,
                    hash=checksum,
                ),
            )
            saving.rollback()
            if _done(conn, event) is not None:
                reason = None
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
    if row is not None and (
        row.body_hash == checksum or _names_more(row, event, content["body"], binding)
    ):
        return row
    return EventResult(
        sequence=event.sequence,
        event_id=event.event_id,
        status="conflict",
        reason="event_conflict" if row is None else "sequence_conflict",
    )


class _Settled(Exception):
    """Another try decided about this event first. Nothing was written."""


class _Revoked(Exception):
    """The device was revoked before its event was carried out. Nothing was written."""


def _run(
    access: Access,
    subject: str,
    binding: Binding,
    device_id: UUID,
    event: DeviceEvent,
    readers: frozenset[UUID] = frozenset(),
) -> tuple[str, str | None]:
    """Carry it out under its own identifier, so that a repeat has no second effect."""
    body, key = event.body, event.event_id
    place = {"device": device_id, "sequence": event.sequence}

    def undecided(conn: Connection) -> None:
        # Holds the outcome back until this effect is saved or undone.
        found = conn.execute(_WAITING, place).one()
        if found.status != "received":
            raise _Settled
        if found.revoked_at is not None:
            raise _Revoked

    try:
        if isinstance(body, UseEvent):
            claim = submit_claim(
                access, subject, binding, key, body.session_id, body.request, undecided
            ).result
            return claim.decision, claim.reason
        if isinstance(body, ReadingEvent):
            record_reading(access, subject, binding, key, body.request, undecided)
        else:
            record_hold(
                access,
                subject,
                binding,
                key,
                body.loop_id,
                body.request,
                event.recorded_by,
                undecided,
                readers,
            )
    except _Settled:
        # The saved outcome counts, and not this one.
        return "quarantined", "already_settled"
    except _Revoked:
        return "quarantined", "device_revoked"
    except Refused as refusal:
        return "quarantined", refusal.code
    except CommandDenied:
        # Somebody else used this identifier for a command.
        return "quarantined", "command_conflict"
    except (DataError, IntegrityError):
        # One impossible event must not keep all later ones on the device.
        return "quarantined", "not_storable"
    return "accepted", None


def _content(event: DeviceEvent) -> tuple[str, datetime, dict[str, Any]]:
    """The type, time and content that the event leaves when it is carried out."""
    body = event.body
    if isinstance(body, UseEvent):
        found = "session.use_claimed", claim_content(body.session_id, body.request)
    elif isinstance(body, ReadingEvent):
        found = "reading.recorded", body.request.model_dump(mode="json")
    else:
        found = "loop.held", hold_content(body.loop_id, body.request)
    return found[0], _moment(event), found[1]


def _done(conn: Connection, event: DeviceEvent) -> tuple[str, str | None] | None:
    """What this very event did already, whoever sent it and on whatever way."""
    body = event.body
    target = (
        body.session_id
        if isinstance(body, UseEvent)
        else body.request.meter_id
        if isinstance(body, ReadingEvent)
        else body.loop_id
    )
    done = conn.execute(
        _EFFECTS[body.kind], {"event": event.event_id, "target": target}
    ).one_or_none()
    if not isinstance(body, HoldEvent) and event.recorded_by != conn.scalar(
        _AUTHOR, {"event": event.event_id}
    ):
        # The same content of somebody else is not this event either.
        return None
    saved = read_saved(conn, event.event_id)
    kind, at, content = _content(event)
    # Something else under the same number is not this event.
    if done is not None and saved == (kind, at, content):
        return done.decision, done.reason
    if isinstance(body, UseEvent) and saved is not None:
        # A use that was recorded online also names the version of its session.
        online = {k: v for k, v in saved[2].items() if k != "version"}
        if (saved[0], saved[1], online) == ("session.use_recorded", at, content):
            return "accepted", None
    return None


def _settle(
    access: Access,
    binding: Binding,
    device_id: UUID,
    event: DeviceEvent,
    outcome: tuple[str, str | None],
) -> Row[Any]:
    """Note the outcome once. An effect that somebody saved outranks a refusal."""
    status, reason = outcome
    place = {"device": device_id, "sequence": event.sequence}
    with scoped_transaction(access.engine, binding.scope) as conn:
        # Waits for another try that is just saving its effect.
        conn.execute(_WAITING, place)
        done = _done(conn, event)
        if done is not None:
            status, reason = done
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
    with scoped_transaction(access.engine, binding.scope) as conn:
        given = {"device": device_id, "proof": request.proof or ""}
        proven = conn.scalar(_PROVEN, given)
        if proven is None:
            # Nobody enrolled it here. Do not look again, because by then somebody could
            # have, and nothing would have checked the proof.
            raise Refused(404, "unknown_device")
        if not proven or not request.proof:
            raise Refused(403, "device_not_proven")
    results = []
    for event in request.events:
        row = _receive(access, binding, device_id, event)
        if isinstance(row, EventResult):
            results.append(row)
            continue
        status, reason = row.status, row.reason
        if status == "accepted" and isinstance(event.body, HoldEvent):
            # Whoever is named only now cannot release it either.
            if _run(access, subject, binding, device_id, event)[0] != "accepted":
                status, reason = "retry", None
        if status == "received":
            if (
                isinstance(event.body, HoldEvent)
                or row.recorded_by == binding.scope.principal_id
            ):
                # If a hold was interrupted, the reader from the first time counts too.
                first = _stored(row, event)
                names = _readers(event)
                outcome = _run(access, subject, binding, device_id, first, names)
                row = _settle(access, binding, device_id, first, outcome)
                status, reason = row.status, row.reason
            else:
                # Only the person who recorded it can finish what was interrupted.
                status, reason = "retry", "other_person"
        if status == "quarantined" and _own(event, binding.scope.principal_id):
            # Its first request can still have arrived after this copy was refused.
            with scoped_transaction(access.engine, binding.scope) as conn:
                status, reason = _done(conn, event) or (status, reason)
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


def _opened(row: Mapping[Any, Any], access: Access) -> dict[str, Any]:
    found = dict(row)
    operator, batch, line = (
        found.pop(name) for name in ("operator_id", "batch_id", "line")
    )
    found["patient_ref"] = access.patients.open(
        operator, batch, line, found["patient_ref"]
    )
    return found


def read_copy(
    access: Access,
    subject: str,
    binding: Binding,
    device_id: UUID,
    proof: str | None = None,
) -> WorkingCopy:
    """Only a device that still works gets one. A lost one must stop knowing.

    It proves which one it is, because the copy holds the names of patients.
    """
    for action in ("device.sync", "session.read", "stock.read"):
        access.read(subject, binding, action)
    limit: dict[str, object] = {"limit": MAX_COPY + 1}
    with scoped_transaction(access.engine, binding.scope) as conn:
        # Nobody can revoke it between this look and the names.
        locked = text(f"{_DEVICE} FOR UPDATE")
        device = conn.execute(locked, {"device": device_id}).one_or_none()
        if device is None:
            raise Refused(404, "unknown_device")
        if device.revoked_at is not None:
            raise Refused(409, "device_revoked")
        # A device from before the rule registers its first proof with this look.
        # Under 32 characters that secret can be guessed, so it is not sent on.
        if (
            not proof
            or not 32 <= len(proof) <= 128
            or not conn.scalar(_PROVEN, {"device": device_id, "proof": proof})
        ):
            raise Refused(403, "device_not_proven")
        # Before the reads, so that the copy is never newer than it says.
        taken_at = conn.scalar(text("SELECT clock_timestamp()"))
        timezone = conn.scalar(text("SELECT timezone FROM public.site"))
        sessions = conn.execute(_RUNNING, limit | {"scanned": False}).mappings().all()
        serials = load_serials(
            conn,
            # The policy can have ended, or become stricter, since the last test.
            """WHERE s.state = 'AVAILABLE' AND h.uses < s.max_uses
                 AND public.reuse_block(s.id, clock_timestamp()) IS NULL
               ORDER BY s.normalized_serial COLLATE "C" LIMIT :limit""",
            limit,
        )
        lots = load_lots(
            conn,
            """WHERE l.expiry >= (SELECT timezone(timezone, now())::date
                                  FROM public.site)""",
            limit,
        )
        kits = load_kits(conn).kits
        scanned = conn.execute(_RUNNING, limit | {"scanned": True}).mappings().all()
        booked = conn.execute(_BOOKED, limit).mappings().all()
        stations = conn.scalars(
            text("SELECT station_id FROM public.centre_station ORDER BY station_id")
        ).all()
        meters = conn.execute(_COPIED_METERS, limit).mappings().all()
    # Somebody can have scanned for a session between the two looks.
    late = {row["session_id"] for row in scanned}
    return WorkingCopy(
        taken_at=taken_at,
        timezone=timezone,
        sessions=tuple(
            RunningSession(**_opened(row, access))
            for row in sessions[:MAX_COPY]
            if row["session_id"] not in late
        ),
        kits=kits,
        serials=serials[:MAX_COPY],
        lots=lots[:MAX_COPY],
        complete=max(len(x) for x in (sessions, serials, lots, booked, meters, scanned))
        <= MAX_COPY,
        booked=tuple(
            CopiedBooking(**_opened(row, access)) for row in booked[:MAX_COPY]
        ),
        stations=tuple(stations),
        scanned=tuple(
            RunningSession(**_opened(row, access)) for row in scanned[:MAX_COPY]
        ),
        meters=tuple(
            CopiedMeter(
                **{k: v for k, v in row.items() if k != "maximum"},
                maximum=None if row["maximum"] is None else exact(row["maximum"]),
            )
            for row in meters[:MAX_COPY]
        ),
    )


def list_devices(access: Access, subject: str, binding: Binding) -> DeviceList:
    access.read(subject, binding, "sync.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        rows = conn.execute(_DEVICES, {"limit": MAX_DEVICES + 1}).mappings().all()
    return DeviceList(
        devices=tuple(DeviceView(**row) for row in rows[:MAX_DEVICES]),
        more=len(rows) > MAX_DEVICES,
    )
