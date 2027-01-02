"""Keep an owner on every disrupted booking until the care team is done with it."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.events.service import Receipt
from app.followup.contracts import (
    BookedSession,
    BookingHistory,
    FollowUp,
    FollowUpList,
    FollowUpResult,
    FollowUpWithHistory,
    Incident,
    IncidentRequest,
    IncidentResult,
    Moved,
    PlanRequest,
    ResolveRequest,
    Step,
)
from app.identity.access import Access, Binding
from app.identity.scope import Scope, scoped_transaction
from app.sessions.lifecycle import Refused, State
from app.sessions.service import run_command, to_receipt

LIMIT = 200
_REFUSED: dict[str, tuple[int, str, Literal["never", "after_refresh"]]] = {
    "DC060": (404, "not_found", "never"),
    "DC061": (409, "already_followed", "after_refresh"),
    "DC062": (409, "already_resolved", "after_refresh"),
    "DC063": (409, "stale_revision", "after_refresh"),
    "DC064": (409, "nothing_to_follow", "never"),
    "DC065": (409, "wrong_replacement", "never"),
}
_SESSION = """
    SELECT s.booking_id, s.id AS session_id, s.state,
           r.payload ->> 'source_booking_id' AS source_booking_id,
           CAST(r.payload ->> 'service_date' AS date) AS service_date,
           r.payload ->> 'shift_code' AS shift_code
    FROM public.care_session s
    JOIN public.import_row r
      ON (r.operator_id, r.batch_id, r.line) = (s.operator_id, s.batch_id, s.line)
"""
_LAST = """
    SELECT DISTINCT ON (f.link_id) f.* FROM public.follow_up f
    ORDER BY f.link_id, f.revision DESC
"""
_OPEN = f"""
    SELECT f.*, b.incident_id, b.booking_id FROM ({_LAST}) f
    JOIN public.incident_booking b ON (b.operator_id, b.site_id, b.entity_key, b.id)
         = (f.operator_id, f.site_id, f.entity_key, f.link_id)
"""
# Lost sessions, unless somebody follows them or settled them after the loss. Each one
# looks up its own steps, so the time does not grow with everything ever followed.
_UNASSIGNED = """ WHERE s.state IN ('missed', 'shortened', 'cancelled') AND NOT EXISTS (
                    SELECT FROM public.incident_booking b
                    CROSS JOIN LATERAL (
                        SELECT f.state, f.created_at FROM public.follow_up f
                        WHERE (f.operator_id, f.site_id, f.entity_key, f.link_id)
                              = (b.operator_id, b.site_id, b.entity_key, b.id)
                        ORDER BY f.revision DESC LIMIT 1) f
                    WHERE (b.operator_id, b.site_id, b.entity_key, b.booking_id)
                          = (s.operator_id, s.site_id, s.entity_key, s.booking_id)
                      AND (f.state IN ('open', 'proposed') OR f.created_at >= (
                            SELECT max(e.created_at) FROM public.session_event e
                            WHERE (e.operator_id, e.site_id, e.entity_key, e.session_id)
                                  = (s.operator_id, s.site_id, s.entity_key, s.id))))
"""
_ADD_INCIDENT = text("""
    INSERT INTO public.incident
        (operator_id, site_id, entity_id, id, task_id, reason, actor_id)
    VALUES (:operator, :site, :entity, :event, :task, :reason, :actor)
""")
_ADD_BOOKING = text("""
    INSERT INTO public.incident_booking
        (operator_id, site_id, entity_id, incident_id, booking_id, actor_id)
    VALUES (:operator, :site, :entity, :event, :booking, :actor) RETURNING id
""")
_ADD_STEP = text("""
    INSERT INTO public.follow_up
        (operator_id, site_id, entity_id, link_id, revision, event_id, owner_id, due_at,
         action, state, reason, proposed_on, replacement_id, actor_id)
    VALUES (:operator, :site, :entity, :link, :revision, :event, :owner, :due,
            :action, :state, :reason, :on, :replacement, :actor)
""")


@dataclass(frozen=True)
class Opened:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: IncidentResult
    created: bool


@dataclass(frozen=True)
class Stepped:
    result: FollowUpResult
    created: bool


def _run(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    event_type: str,
    at: datetime,
    payload: dict[str, Any],
    write: Callable[[Connection], None],
) -> tuple[Receipt, bool]:
    def guarded(conn: Connection) -> None:
        try:
            write(conn)
        except DBAPIError as exc:
            code = getattr(exc.orig, "sqlstate", None)
            if code == "42501":
                raise PermissionError from exc
            if code in _REFUSED:
                status, name, retry = _REFUSED[code]
                raise Refused(status, name, retry=retry) from exc
            raise

    return run_command(access, subject, binding, key, event_type, at, payload, guarded)


def _base(scope: Scope, key: UUID) -> dict[str, Any]:
    return dict(
        operator=scope.operator_id,
        site=scope.site_id,
        entity=scope.entity_id,
        actor=scope.principal_id,
        event=key,
    )


def _sessions(conn: Connection, where: str, **given: Any) -> dict[UUID, BookedSession]:
    rows = conn.execute(text(_SESSION + where), given).mappings()
    return {
        row["booking_id"]: BookedSession.model_validate(
            {k: v for k, v in row.items() if k != "booking_id"}
        )
        for row in rows
    }


def _booking(conn: Connection, session_id: UUID) -> UUID | None:
    booking: UUID | None = conn.scalar(
        text("SELECT booking_id FROM public.care_session WHERE id = :id"),
        {"id": session_id},
    )
    return booking


def _require_owner(conn: Connection, owner_id: UUID, due_at: datetime) -> None:
    if conn.scalar(text("SELECT :due <= clock_timestamp()"), {"due": due_at}):
        raise Refused(422, "due_in_past", ("due_at",))
    if not conn.scalar(text("SELECT public.works_here(:owner)"), {"owner": owner_id}):
        raise Refused(422, "unknown_owner", ("owner_id",))


def _follow_ups(conn: Connection, rows: Sequence[Any]) -> list[FollowUp]:
    named = {row.booking_id for row in rows} | {
        row.replacement_id for row in rows if row.replacement_id
    }
    sessions = _sessions(conn, " WHERE s.booking_id = ANY(:ids)", ids=list(named))
    return [
        FollowUp(
            follow_up_id=row.link_id,
            incident_id=row.incident_id,
            session=sessions[row.booking_id],
            revision=row.revision,
            state=row.state,
            owner_id=row.owner_id,
            due_at=row.due_at,
            action=row.action,
            reason=row.reason,
            proposed_on=row.proposed_on,
            replacement=sessions.get(row.replacement_id),
            decided_by=row.actor_id,
            decided_at=row.created_at,
        )
        for row in rows
    ]


def _incident(conn: Connection, incident_id: UUID) -> Incident:
    found = conn.execute(
        text("SELECT * FROM public.incident WHERE id = :id"), {"id": incident_id}
    ).one_or_none()
    if found is None:
        raise Refused(404, "not_found")
    rows = conn.execute(
        text(_OPEN + " WHERE b.incident_id = :id ORDER BY f.due_at, f.link_id"),
        {"id": incident_id},
    ).all()
    steps: dict[UUID, list[Step]] = {row.link_id: [] for row in rows}
    past = conn.execute(
        text("""SELECT * FROM public.follow_up WHERE link_id = ANY(:links)
                ORDER BY revision"""),
        {"links": list(steps)},
    ).all()
    named = list({step.replacement_id for step in past if step.replacement_id})
    sessions = _sessions(conn, " WHERE s.booking_id = ANY(:ids)", ids=named)
    for step in past:
        steps[step.link_id].append(
            Step(
                revision=step.revision,
                state=step.state,
                owner_id=step.owner_id,
                due_at=step.due_at,
                action=step.action,
                reason=step.reason,
                proposed_on=step.proposed_on,
                replacement=sessions.get(step.replacement_id),
                decided_by=step.actor_id,
                decided_at=step.created_at,
            )
        )
    return Incident(
        incident_id=found.id,
        task_id=found.task_id,
        reason=found.reason,
        opened_at=found.created_at,
        opened_by=found.actor_id,
        follow_ups=tuple(
            FollowUpWithHistory(**dict(f), history=tuple(steps[f.follow_up_id]))
            for f in _follow_ups(conn, rows)
        ),
    )


def open_incident(
    access: Access, subject: str, binding: Binding, key: UUID, request: IncidentRequest
) -> Opened:
    """Join every affected session to one incident, each with its own owner."""
    access.read(subject, binding, "followup.record")

    def write(conn: Connection) -> None:
        base = _base(binding.scope, key)
        if request.task_id is not None and not conn.scalar(
            text("SELECT EXISTS (SELECT FROM public.handover_task WHERE id = :id)"),
            {"id": request.task_id},
        ):
            raise Refused(404, "not_found", ("task_id",))
        conn.execute(
            _ADD_INCIDENT, dict(**base, task=request.task_id, reason=request.reason)
        )
        found = []
        for affected in request.sessions:
            _require_owner(conn, affected.owner_id, affected.due_at)
            booking = _booking(conn, affected.session_id)
            if booking is None:
                raise Refused(404, "not_found", ("session_id",))
            found.append((booking, affected))
        # Always in the same order, so that two incidents cannot block each other.
        for booking, affected in sorted(found, key=lambda pair: pair[0]):
            link = conn.scalar(_ADD_BOOKING, dict(**base, booking=booking))
            conn.execute(
                _ADD_STEP,
                dict(
                    **base,
                    link=link,
                    revision=1,
                    owner=affected.owner_id,
                    due=affected.due_at,
                    action=affected.action,
                    state="open",
                    reason=None,
                    on=None,
                    replacement=None,
                ),
            )

    receipt, created = _run(
        access,
        subject,
        binding,
        key,
        "followup.incident_opened",
        request.opened_at,
        request.model_dump(mode="json"),
        write,
    )
    with scoped_transaction(access.engine, binding.scope, one_moment=True) as conn:
        incident = _incident(conn, receipt.event_id)
    return Opened(
        IncidentResult(receipt=to_receipt(receipt), incident=incident), created
    )


def _step(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    follow_up_id: UUID,
    event_type: str,
    at: datetime,
    payload: dict[str, Any],
    write: Callable[[Connection, Any], dict[str, Any]],
) -> Stepped:
    def add(conn: Connection) -> None:
        last = conn.execute(
            text(_OPEN + " WHERE f.link_id = :id"), {"id": follow_up_id}
        ).one_or_none()
        if last is None:
            raise Refused(404, "not_found")
        conn.execute(
            _ADD_STEP,
            _base(binding.scope, key) | {"link": follow_up_id} | write(conn, last),
        )

    receipt, created = _run(
        access,
        subject,
        binding,
        key,
        event_type,
        at,
        {"follow_up_id": str(follow_up_id), **payload},
        add,
    )
    with scoped_transaction(access.engine, binding.scope) as conn:
        row = conn.execute(
            text(_OPEN + " WHERE f.link_id = :id"), {"id": follow_up_id}
        ).one()
        (view,) = _follow_ups(conn, [row])
    return Stepped(FollowUpResult(receipt=to_receipt(receipt), follow_up=view), created)


def _replacement(conn: Connection, session_id: UUID | None) -> UUID | None:
    if session_id is None:
        return None
    booking = _booking(conn, session_id)
    if booking is None:
        raise Refused(409, "wrong_replacement")
    return booking


def plan_follow_up(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    follow_up_id: UUID,
    request: PlanRequest,
) -> Stepped:
    """Name the next step, or propose a new date. The follow-up stays unresolved."""
    access.read(subject, binding, "followup.record")

    def write(conn: Connection, last: Any) -> dict[str, Any]:
        _require_owner(conn, request.owner_id, request.due_at)
        proposal = request.proposal
        return dict(
            revision=request.previous_revision + 1,
            owner=request.owner_id,
            due=request.due_at,
            action=request.action,
            state="open" if proposal is None else "proposed",
            reason=None,
            on=proposal and proposal.service_date,
            replacement=_replacement(conn, proposal.session_id if proposal else None),
        )

    return _step(
        access,
        subject,
        binding,
        key,
        follow_up_id,
        "followup.planned",
        request.planned_at,
        request.model_dump(mode="json"),
        write,
    )


def _require_seen(conn: Connection, last: Any, seen: State | None) -> None:
    """Nobody settles a loss that they could not know about.

    The lock waits for whoever changes the session now, and stops the next one.
    """
    session = conn.execute(
        text("""SELECT id, state FROM public.care_session
                WHERE booking_id = :booking FOR UPDATE"""),
        {"booking": last.booking_id},
    ).one()
    if seen is not None:
        changed = session.state != seen
    else:
        changed = conn.scalar(
            text("""SELECT EXISTS (SELECT FROM public.session_event
                    WHERE session_id = :session AND created_at > :step
                      AND kind IN ('missed', 'shortened', 'cancelled'))"""),
            {"session": session.id, "step": last.created_at},
        )
    if changed:
        raise Refused(409, "stale_revision", ("session_state",), "after_refresh")


def resolve_follow_up(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    follow_up_id: UUID,
    request: ResolveRequest,
) -> Stepped:
    """End a follow-up. A manager cannot, even if the shift was handed over."""
    access.read(subject, binding, "followup.resolve")

    def write(conn: Connection, last: Any) -> dict[str, Any]:
        _require_seen(conn, last, request.session_state)
        rebooked = request.resolution == "rebooked"
        if rebooked != (request.replacement_session_id is not None):
            raise Refused(409, "wrong_replacement")
        booking = _replacement(conn, request.replacement_session_id)
        on: date | None = None
        if booking is not None:
            session = _sessions(conn, " WHERE s.booking_id = :id", id=booking)
            on = session[booking].service_date
        return dict(
            revision=request.previous_revision + 1,
            owner=last.owner_id,
            due=last.due_at,
            action=last.action,
            state=request.resolution,
            reason=request.reason,
            on=on,
            replacement=booking,
        )

    return _step(
        access,
        subject,
        binding,
        key,
        follow_up_id,
        "followup.resolved",
        request.resolved_at,
        request.model_dump(mode="json"),
        write,
    )


# For a report that counts several things in one statement.
COUNT_UNASSIGNED = f"SELECT count(*) FROM ({_SESSION}{_UNASSIGNED}) lost"


def count_unassigned(conn: Connection) -> int:
    """On the caller's scoped transaction. The caller authorizes."""
    return conn.execute(text(COUNT_UNASSIGNED)).scalar_one()


def read_follow_ups(access: Access, subject: str, binding: Binding) -> FollowUpList:
    """Everything that is unresolved, and what nobody took care of yet."""
    access.read(subject, binding, "followup.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        now: datetime = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
        rows = conn.execute(
            text(
                _OPEN
                + """ WHERE f.state IN ('open', 'proposed')
                      ORDER BY f.due_at, f.link_id LIMIT :most"""
            ),
            {"most": LIMIT + 1},
        ).all()
        lost = _sessions(
            conn,
            _UNASSIGNED + " ORDER BY service_date DESC, s.id LIMIT :most",
            most=LIMIT + 1,
        )
        return FollowUpList(
            as_of=now,
            follow_ups=tuple(_follow_ups(conn, rows[:LIMIT])),
            unassigned=tuple(lost.values())[:LIMIT],
            more=max(len(rows), len(lost)) > LIMIT,
        )


_MOVES = """
    SELECT b.booking_id AS original, f.replacement_id AS later, b.incident_id,
           i.reason AS incident_reason, f.reason, f.actor_id, f.created_at
    FROM public.follow_up f
    JOIN public.incident_booking b ON (b.operator_id, b.site_id, b.entity_key, b.id)
         = (f.operator_id, f.site_id, f.entity_key, f.link_id)
    JOIN public.incident i ON (i.operator_id, i.site_id, i.entity_key, i.id)
         = (b.operator_id, b.site_id, b.entity_key, b.incident_id)
    WHERE f.state = 'rebooked'"""


def read_history(
    access: Access, subject: str, binding: Binding, session_id: UUID
) -> BookingHistory:
    """Follow the agreed changes in both directions, one booking at a time."""
    access.read(subject, binding, "session.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        booking = _booking(conn, session_id)
        if booking is None:
            raise Refused(404, "not_found")
        seen, waiting = {booking}, [booking]
        moves: dict[UUID, Any] = {}
        while waiting:
            rows = conn.execute(
                text(
                    f"""{_MOVES} AND f.replacement_id = :booking
                        UNION ALL {_MOVES} AND b.booking_id = :booking"""
                ),
                {"booking": waiting.pop()},
            )
            for row in rows:
                # A booking replaces at most one other.
                moves[row.later] = row
                for found in (row.original, row.later):
                    if found not in seen:
                        seen.add(found)
                        waiting.append(found)
        sessions = _sessions(conn, " WHERE s.booking_id = ANY(:ids)", ids=list(seen))
    return BookingHistory(
        bookings=tuple(
            sorted(
                sessions.values(),
                key=lambda s: (s.service_date, s.shift_code, s.session_id),
            )
        ),
        moves=tuple(
            Moved(
                from_session_id=sessions[row.original].session_id,
                to_session_id=sessions[row.later].session_id,
                incident_id=row.incident_id,
                incident_reason=row.incident_reason,
                reason=row.reason,
                decided_by=row.actor_id,
                decided_at=row.created_at,
            )
            for row in sorted(moves.values(), key=lambda row: row.created_at)
        ),
    )


def read_incident(
    access: Access, subject: str, binding: Binding, incident_id: UUID
) -> Incident:
    access.read(subject, binding, "followup.read")
    with scoped_transaction(access.engine, binding.scope, one_moment=True) as conn:
        return _incident(conn, incident_id)
