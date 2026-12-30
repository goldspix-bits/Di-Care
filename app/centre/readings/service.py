"""Record readings and release loops. The database judges both.

A reading is never a release. A release needs an authorised person who took no
part in the evidence, a fresh second factor and one good reading for each check.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.centre.guard.service import LoopState, combine
from app.centre.readings.contracts import (
    Check,
    LoopView,
    OnLoop,
    OpenHold,
    ReadingRequest,
    ReadingResult,
    ReleaseRequest,
    ReleaseResult,
)
from app.centre.writer.service import blocks, ends
from app.identity.access import Access, Binding
from app.identity.proof import use_proof
from app.identity.scope import scoped_transaction
from app.sessions.contracts import CommandReceipt
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command

_REFUSED: dict[str, tuple[int, str, Literal["never", "after_refresh"]]] = {
    "DC002": (409, "release_unknown", "never"),
    "DC010": (404, "unknown_loop", "never"),
    "DC011": (409, "stale_version", "after_refresh"),
    "DC012": (409, "policy_missing", "never"),
    "DC013": (409, "stale_policy", "after_refresh"),
    "DC014": (403, "not_independent", "never"),
    "DC015": (409, "evidence_incomplete", "after_refresh"),
    "DC016": (403, "step_up_required", "never"),
}
_READ = text("""
    INSERT INTO public.asset_reading
        (operator_id, site_id, entity_id, id, meter_id, value, unit, captured_at, actor_id)
    VALUES (:operator, :site, :entity, :event, :meter, CAST(:value AS numeric), :unit,
            :captured, :actor)
""")
# The database keeps it with the reading, see `judge_reading`.
_KNOWN = text("SELECT set_config('care.known_holds', :holds, true)")
_READING = text("""
    SELECT r.review, EXISTS (SELECT FROM public.loop_hold h
                             WHERE (h.operator_id, h.id) = (r.operator_id, r.id)) AS held
    FROM public.asset_reading r WHERE r.id = :event
""")
_RELEASE = text("""
    SELECT public.release_loop(:event, :loop, :version, :revision, :readings, :proof, :reason)
""")
_RELEASED = text("""
    SELECT version, valid_until FROM public.release_evidence WHERE id = :event
""")
# Readings, holds and releases lock this row, so what follows belongs together.
_LOOP = text("""
    SELECT version, status, policy_id, released_at, release_until, confirmed_version,
           confirmed_at, confirmed_until
    FROM public.centre_loop WHERE loop_id = :loop
    FOR SHARE
""")
_HOLDS = text("""
    SELECT id, policy_version, opened_at FROM public.loop_hold
    WHERE loop_id = :loop AND release_event_id IS NULL ORDER BY opened_at, id
""")
_LAST_HOLD = text("""
    SELECT id FROM public.loop_hold
    WHERE loop_id = :loop ORDER BY opened_at DESC, id DESC LIMIT 1
""")
_CHECKS = text("""
    SELECT c.kind, c.unit, c.maximum, c.max_age_minutes, last.*
    FROM public.loop_check c LEFT JOIN LATERAL (
        SELECT r.id AS reading_id, r.value, r.unit AS reading_unit, r.captured_at, r.review
        FROM public.asset_reading r JOIN public.asset_meter m ON m.id = r.meter_id
        WHERE m.loop_id = c.loop_id AND m.kind = c.kind
        ORDER BY r.received_at DESC LIMIT 1
    ) last ON true
    WHERE c.loop_id = :loop AND c.revision = :revision ORDER BY c.kind
""")

_RUNNING = text("""
    SELECT s.id AS session_id, s.station_id,
           r.payload->>'source_booking_id' AS source_booking_id,
           r.payload->>'patient_ref' AS patient_ref
    FROM public.care_session s
    JOIN public.centre_station p ON (p.operator_id, p.site_id, p.entity_key, p.station_id)
         = (s.operator_id, s.site_id, s.entity_key, s.station_id)
    JOIN public.import_row r ON (r.operator_id, r.batch_id, r.line)
         = (s.operator_id, s.batch_id, s.line)
    WHERE s.state = 'started' AND p.loop_id = :loop
    ORDER BY s.station_id, r.payload->>'source_booking_id' COLLATE "C"
""")


@dataclass(frozen=True)
class Read:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: ReadingResult
    created: bool


@dataclass(frozen=True)
class Released:
    result: ReleaseResult
    created: bool


def _plain(value: object) -> str:
    return f"{value:f}"


def record_reading(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    request: ReadingRequest,
    before: Callable[[Connection], None] | None = None,
) -> Read:
    """Keep the reading, whatever it says. Over the limit, it also holds its loop.

    `before` runs first in the transaction, and only if nothing was saved yet.
    """
    access.read(subject, binding, "reading.record")
    scope = binding.scope

    def write(conn: Connection) -> None:
        if before is not None:
            before(conn)
        known = conn.scalar(
            text("SELECT true FROM public.asset_meter WHERE id = :meter"),
            {"meter": request.meter_id},
        )
        if known is None:
            raise Refused(404, "unknown_meter")
        conn.execute(_KNOWN, {"holds": ",".join(map(str, request.known_holds))})
        conn.execute(
            _READ,
            dict(
                operator=scope.operator_id,
                site=scope.site_id,
                entity=scope.entity_id,
                event=key,
                meter=request.meter_id,
                value=request.value,
                unit=request.unit,
                captured=request.captured_at,
                actor=scope.principal_id,
            ),
        )

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "reading.recorded",
        request.captured_at,
        request.model_dump(mode="json"),
        write,
    )
    with scoped_transaction(access.engine, scope) as conn:
        found = conn.execute(_READING, {"event": receipt.event_id}).one()
    return Read(
        ReadingResult(
            receipt=CommandReceipt(
                event_id=receipt.event_id, accepted_at=receipt.accepted_at
            ),
            reading_id=receipt.event_id,
            review=found.review,
            held=found.held,
        ),
        created,
    )


def read_loop(
    access: Access, subject: str, binding: Binding, loop_id: UUID
) -> LoopView:
    access.read(subject, binding, "loop.read")
    sees_patients = access.policy.allows(binding, "session.read") is True
    with scoped_transaction(access.engine, binding.scope) as conn:
        given = {"loop": loop_id}
        row = conn.execute(_LOOP, given).mappings().one_or_none()
        if row is None:
            raise Refused(404, "unknown_loop")
        state = LoopState(**row)
        revision = conn.scalar(
            text("SELECT max(revision) FROM public.loop_policy WHERE loop_id = :loop"),
            given,
        )
        holds = conn.execute(_HOLDS, given).all()
        last_hold = conn.scalar(_LAST_HOLD, given)
        checks = conn.execute(_CHECKS, {**given, "revision": revision}).all()
        running = (
            conn.execute(_RUNNING, given).mappings().all() if sees_patients else None
        )
        # First, because what ends in between has to be seen as a reason.
        until = ends(conn).get(loop_id)
        blocked = blocks(conn).get(loop_id)
        now: datetime = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
    readiness = combine(state.readiness(now), blocked)
    return LoopView(
        loop_id=loop_id,
        loop_version=state.version,
        readiness=readiness,
        ready_for_seconds=state.seconds_left(readiness, now, until),
        policy_revision=revision,
        checked_at=now,
        last_hold_id=last_hold,
        holds=tuple(
            OpenHold(
                hold_id=hold.id,
                policy_version=hold.policy_version,
                opened_at=hold.opened_at,
            )
            for hold in holds
        ),
        checks=tuple(
            Check(
                kind=check.kind,
                unit=check.unit,
                maximum=_plain(check.maximum),
                max_age_minutes=check.max_age_minutes,
                reading_id=check.reading_id,
                value=None if check.value is None else _plain(check.value),
                reading_unit=check.reading_unit,
                captured_at=check.captured_at,
                review=check.review,
            )
            for check in checks
        ),
        running=None if running is None else tuple(OnLoop(**row) for row in running),
    )


def release_loop(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    loop_id: UUID,
    version: int,
    request: ReleaseRequest,
) -> Released:
    """Close every open hold and release the loop for the time the site allows."""
    access.read(subject, binding, "loop.release")

    def write(conn: Connection) -> None:
        use_proof(conn, request.proof_id, "loop.release", f"loop/{loop_id}", key)
        try:
            conn.execute(
                _RELEASE,
                dict(
                    event=key,
                    loop=loop_id,
                    version=version,
                    revision=request.policy_revision,
                    readings=list(request.readings),
                    proof=request.proof_id,
                    reason=request.reason,
                ),
            )
        except DBAPIError as exc:
            code = getattr(exc.orig, "sqlstate", None)
            if code == "42501":
                raise PermissionError from exc
            if code in _REFUSED:
                status, name, retry = _REFUSED[code]
                raise Refused(status, name, retry=retry) from exc
            raise

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "loop.released",
        request.released_at,
        {
            "loop_id": str(loop_id),
            "loop_version": version,
            **request.model_dump(mode="json"),
        },
        write,
    )
    with scoped_transaction(access.engine, binding.scope) as conn:
        found = conn.execute(_RELEASED, {"event": receipt.event_id}).one()
    return Released(
        ReleaseResult(
            receipt=CommandReceipt(
                event_id=receipt.event_id, accepted_at=receipt.accepted_at
            ),
            loop_id=loop_id,
            loop_version=found.version,
            valid_until=found.valid_until,
        ),
        created,
    )
