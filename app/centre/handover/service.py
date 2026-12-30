"""Show what the next shift lacks, and hand it over with an owner for each gap."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from functools import partial
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.centre.guard.service import LoopState, combine
from app.centre.handover import rules
from app.centre.handover.contracts import (
    CheckRequest,
    CheckResult,
    CloseTaskRequest,
    CloseTaskResult,
    LoopReadiness,
    MissingReading,
    ShiftReadiness,
    StaffCount,
    Task,
    TaskRequest,
)
from app.centre.outages.service import faulty
from app.centre.writer.service import blocks, ends
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt

# How often a check looks again, if the figures change while it is saved.
TRIES = 5
# Sessions that still need a station. One with its recorded use has its kit.
_SHIFT = """
    SELECT s.id, s.state FROM public.care_session s
    JOIN public.import_row r
      ON (r.operator_id, r.batch_id, r.line) = (s.operator_id, s.batch_id, s.line)
    WHERE r.payload ->> 'service_date' = :day AND r.payload ->> 'shift_code' = :shift
"""
_BOOKINGS = text(f"""
    SELECT count(*) AS booked,
           count(*) FILTER (WHERE b.state IN ('draft', 'started')) AS open,
           count(*) FILTER (WHERE b.state IN ('draft', 'started') AND NOT EXISTS (
               SELECT FROM public.serial_use u WHERE u.session_id = b.id)) AS kits
    FROM ({_SHIFT}) b
""")
_STATIONS = text("SELECT station_id, loop_id FROM public.centre_station")
_LOOPS = text("""
    SELECT loop_id, version, status, policy_id, released_at, release_until,
           confirmed_version, confirmed_at, confirmed_until
    FROM public.centre_loop WHERE loop_id = ANY(:loops) ORDER BY loop_id
""")
_MISSING = """
    SELECT c.loop_id, c.kind FROM public.loop_check c
    WHERE c.loop_id = ANY(:loops) AND c.revision = (
        SELECT max(p.revision) FROM public.loop_policy p WHERE p.loop_id = c.loop_id)
      AND NOT coalesce((
        SELECT r.review IS NULL AND r.captured_at
               > {clock} - c.max_age_minutes * interval '1 minute'
        FROM public.asset_reading r JOIN public.asset_meter m ON m.id = r.meter_id
        WHERE m.loop_id = c.loop_id AND m.kind = c.kind
        ORDER BY r.received_at DESC LIMIT 1), false)
    ORDER BY c.loop_id, c.kind
"""
MISSING = _MISSING.format(clock="clock_timestamp()")
_RECIPE = text("""
    SELECT item_id, sum(qty) AS qty FROM public.recipe_component
    WHERE recipe_id = :recipe GROUP BY item_id
""")
_NEWER = text("""
    SELECT n.id FROM public.kit_recipe k
    JOIN public.kit_recipe n ON n.code = k.code AND n.revision > k.revision
    WHERE k.id = :recipe ORDER BY n.revision DESC LIMIT 1
""")
_HERE = text("""
    SELECT owner FROM unnest(CAST(:owners AS uuid[])) owner
    WHERE public.works_here(owner)
""")
_LATER = text("""
    SELECT now, EXISTS (
        SELECT FROM public.site s WHERE timezone(s.timezone, now)::date
            <> timezone(s.timezone, CAST(:now AS timestamptz))::date) AS midnight,
        EXISTS (
            SELECT FROM public.stock_reservation r WHERE r.cancel_event_id IS NULL
              AND r.expires_at > :now AND r.expires_at <= now) AS freed
    FROM (SELECT clock_timestamp() AS now OFFSET 0) clock
""")
# What was set aside for a session of this shift is there for this shift. Only the
# others are counted, once, because a reservation can end between two looks at it.
_STOCK = text(f"""
    SELECT a.item_id, a.status, a.late,
           greatest(a.on_hand - a.absent - coalesce(o.qty, 0), 0) AS there
    FROM (SELECT l.*, coalesce(l.expiry < CAST(:on AS date), false) AS late
          FROM public.lot_stock l) a
    LEFT JOIN LATERAL (
        SELECT sum(r.qty) AS qty FROM public.stock_reservation r
        WHERE r.lot_id = a.lot_id AND r.cancel_event_id IS NULL
          AND r.expires_at > :now
          AND NOT EXISTS (
              SELECT FROM public.care_session c
              WHERE c.id = r.source_ref AND (c.state IN ('cancelled', 'missed')
                  OR EXISTS (
                      SELECT FROM public.serial_use u WHERE u.session_id = c.id)))
          AND NOT EXISTS (
              SELECT FROM ({_SHIFT}) b
              WHERE b.id = r.source_ref AND b.state IN ('draft', 'started'))
    ) o ON true
    WHERE a.item_id = ANY(:items)
""")
_LAST = text("""
    SELECT revision, recipe_id, staff_present, staff_needed FROM public.shift_check
    WHERE service_date = :on AND shift_code = :shift ORDER BY revision DESC LIMIT 1
""")
_TASKS = text("""
    SELECT id AS task_id, kind, reason, subject_ref, owner_id, due_at,
           created_at AS opened_at
    FROM public.handover_task
    WHERE service_date = :on AND shift_code = :shift AND closed_event_id IS NULL
    ORDER BY due_at, reason, id
""")
_LOCK_SHIFT = text("""
    SELECT pg_advisory_xact_lock(hashtextextended(
        concat_ws(':', 'shift', CAST(:operator AS text), CAST(:site AS text),
                  CAST(:entity AS text), CAST(:on AS text), CAST(:shift AS text)), 0))
""")
_ADD_CHECK = text("""
    INSERT INTO public.shift_check
        (operator_id, site_id, entity_id, id, service_date, shift_code, revision, cutoff,
         recipe_id, bookings, stations, kits, staff_present, staff_needed, loops, gaps,
         actor_id)
    VALUES (:operator, :site, :entity, :event, :on, :shift, :revision, :cutoff,
            :recipe, :bookings, :stations, :kits, :present, :needed,
            CAST(:loops AS jsonb), :gaps, :actor)
""")
_ADD_TASK = text("""
    INSERT INTO public.handover_task
        (operator_id, site_id, entity_id, check_id, service_date, shift_code, kind,
         reason, subject_ref, owner_id, due_at, actor_id)
    VALUES (:operator, :site, :entity, :event, :on, :shift, :kind, :reason, :subject,
            :owner, :due, :actor)
""")
_CLOSE = text("""
    UPDATE public.handover_task SET closed_event_id = :event, outcome = :outcome
    WHERE id = :task
""")


@dataclass(frozen=True)
class Checked:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: CheckResult
    created: bool


@dataclass(frozen=True)
class Closed:
    result: CloseTaskResult
    created: bool


def missing_readings(
    conn: Connection, loop_ids: Sequence[UUID], at: datetime | None = None
) -> tuple[MissingReading, ...]:
    """Checks without a current reading, on the caller's scoped transaction."""
    asked = MISSING if at is None else _MISSING.format(clock=":now")
    return tuple(
        MissingReading(loop_id=row.loop_id, kind=row.kind)
        for row in conn.execute(text(asked), {"loops": list(loop_ids), "now": at})
    )


def _look(
    conn: Connection,
    day: date,
    shift: str,
    recipe_id: UUID | None,
    staff: StaffCount | None,
    fresh: bool,
) -> ShiftReadiness | None:
    """Without `fresh`, the last check supplies the staff and a missing recipe.

    None if something ended by itself during the look, so that it has to begin again.
    """
    # Before anything was read. So nothing had ended by then that is not seen.
    now: datetime = conn.execute(text("SELECT transaction_timestamp()")).scalar_one()
    given = {"on": day, "day": day.isoformat(), "shift": shift, "now": now}
    last = conn.execute(_LAST, given).one_or_none()
    if last is not None and not fresh:
        recipe_id = recipe_id or last.recipe_id
        if last.staff_present is not None:
            staff = StaffCount(present=last.staff_present, needed=last.staff_needed)
    counted = conn.execute(_BOOKINGS, given).one()
    known = counted.booked > 0
    out = faulty(conn)
    working = [s for s in conn.execute(_STATIONS).all() if s.station_id not in out]
    loop_ids = sorted({s.loop_id for s in working})
    blocked = blocks(conn, now)
    loops = []
    ending: list[datetime | None] = []
    for row in conn.execute(_LOOPS, {"loops": loop_ids}).mappings():
        facts = dict(row)
        loop_id = facts.pop("loop_id")
        state = LoopState(**facts)
        ending += [state.release_until, state.confirmed_until]
        loops.append(
            LoopReadiness(
                loop_id=loop_id,
                version=state.version,
                readiness=combine(state.readiness(now), blocked.get(loop_id)),
            )
        )
    missing = missing_readings(conn, loop_ids, now)
    recipe: dict[UUID, Decimal] = {}
    newer: UUID | None = None
    if recipe_id is not None:
        newer = conn.scalar(_NEWER, {"recipe": recipe_id})
        # An older revision says nothing about what a kit needs now.
        rows = conn.execute(_RECIPE, {"recipe": newer or recipe_id}).all()
        recipe = {row.item_id: row.qty for row in rows}
        if not recipe:
            raise Refused(422, "unknown_recipe", ("recipe_id",))
    stock: dict[UUID, rules.Stock] = {}
    for lot in conn.execute(_STOCK, {**given, "items": list(recipe)}):
        before = stock.get(lot.item_id, rules.Stock(Decimal(0), True))
        # A lot that expires before the shift is known to be of no use to it.
        good = lot.status == "usable" and not lot.late
        there = lot.there if good else Decimal(0)
        stock[lot.item_id] = rules.Stock(
            before.quantity + there,
            before.complete and (lot.late or lot.status != "unknown"),
        )
    kits, certain = rules.kits(recipe, stock)
    stations = rules.compare(counted.open if known else None, len(working))
    kit = rules.compare(counted.kits if known else None, kits, certain)
    people = (
        rules.compare(None, None)
        if staff is None
        else rules.compare(staff.needed, staff.present)
    )
    bookings = counted.open if known else None
    # The database judges the age of a reading and of a lot by its own clock.
    later = conn.execute(_LATER, {"now": now}).one()
    if (
        later.midnight
        or later.freed
        or any(
            end is not None and now < end <= later.now
            for end in (*ending, *ends(conn, now).values())
        )
    ):
        return None
    return ShiftReadiness(
        service_date=day,
        shift_code=shift,
        as_of=now,
        revision=0 if last is None else last.revision,
        recipe_id=recipe_id,
        bookings=bookings,
        stations=stations,
        kits=kit,
        staff=people,
        loops=tuple(loops),
        missing_readings=missing,
        gaps=rules.gaps(bookings, stations, kit, people, loops, missing),
        tasks=tuple(Task(**row) for row in conn.execute(_TASKS, given).mappings()),
        newer_recipe_id=newer,
    )


class _Moved(Exception):
    """The figures changed before they were saved."""


def _see(
    access: Access,
    binding: Binding,
    day: date,
    shift: str,
    recipe_id: UUID | None = None,
    staff: StaffCount | None = None,
    fresh: bool = False,
) -> ShiftReadiness:
    """Every figure belongs to one moment."""
    while True:
        with scoped_transaction(access.engine, binding.scope, one_moment=True) as conn:
            seen = _look(conn, day, shift, recipe_id, staff, fresh)
        if seen is not None:
            return seen


def read_shift(
    access: Access,
    subject: str,
    binding: Binding,
    day: date,
    shift: str,
    recipe_id: UUID | None,
) -> ShiftReadiness:
    access.read(subject, binding, "handover.read")
    return _see(access, binding, day, shift, recipe_id)


def _require_valid(
    conn: Connection, seen: ShiftReadiness, tasks: Sequence[TaskRequest]
) -> None:
    names = [(task.kind, task.reason, task.subject_ref) for task in tasks]
    if len(set(names)) != len(names):
        raise Refused(422, "duplicate_task", ("tasks",))
    given = {task.reason for task in tasks if task.kind == "gap"}
    strange = given - set(seen.gaps)
    if strange or any(t.kind == "gap" and t.subject_ref for t in tasks):
        raise Refused(422, "not_a_gap", tuple(sorted(strange)) or ("tasks",))
    # After the wait for the lock, and not when the figures were read.
    now = conn.scalar(text("SELECT clock_timestamp()"))
    if any(task.due_at <= now for task in tasks):
        raise Refused(422, "due_in_past", ("due_at",))
    kept = {t.reason: t.owner_id for t in seen.tasks if t.kind == "gap"}
    owners = {task.owner_id for task in tasks}
    # All of them at the same time.
    here = set(conn.scalars(_HERE, {"owners": list(owners | set(kept.values()))}))
    if owners - here:
        raise Refused(422, "unknown_owner", ("owner_id",))
    # Somebody who no longer works here cannot look after a gap.
    owned = given | {reason for reason, owner in kept.items() if owner in here}
    alone = [gap for gap in seen.gaps if gap not in owned]
    if alone:
        raise Refused(422, "owner_required", tuple(alone))


def record_check(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    day: date,
    shift: str,
    request: CheckRequest,
) -> Checked:
    access.read(subject, binding, "handover.record")
    scope = binding.scope

    def write(looked: ShiftReadiness, conn: Connection) -> None:
        base: dict[str, Any] = dict(
            operator=scope.operator_id,
            site=scope.site_id,
            entity=scope.entity_id,
            actor=scope.principal_id,
            event=key,
            on=day,
            shift=shift,
        )
        names = {k: str(base[k]) for k in ("operator", "site", "entity", "on", "shift")}
        conn.execute(_LOCK_SHIFT, names)
        given = {"on": day, "shift": shift}
        last = conn.execute(_LAST, given).one_or_none()
        revision = 0 if last is None else last.revision
        if not looked.revision == revision == request.previous_revision:
            raise Refused(409, "stale_check", retry="after_refresh")
        # The wait for the lock can have been long, and the figures old by now.
        found = _look(conn, day, shift, request.recipe_id, request.staff, fresh=True)
        if found is None or found != looked.model_copy(
            update={"as_of": found.as_of, "tasks": found.tasks}
        ):
            raise _Moved
        if found.newer_recipe_id is not None:
            raise Refused(
                409, "recipe_superseded", ("recipe_id",), retry="after_refresh"
            )
        seen = looked.model_copy(update={"tasks": found.tasks})
        _require_valid(conn, seen, request.tasks)
        conn.execute(
            _ADD_CHECK,
            dict(
                **base,
                revision=seen.revision + 1,
                cutoff=seen.as_of,
                recipe=seen.recipe_id,
                bookings=seen.bookings,
                stations=seen.stations.have,
                kits=seen.kits.have,
                present=seen.staff.have,
                needed=seen.staff.need,
                loops=json.dumps([loop.model_dump(mode="json") for loop in seen.loops]),
                gaps=list(seen.gaps),
            ),
        )
        new_ones = {(t.kind, t.reason, t.subject_ref) for t in request.tasks}
        for task in seen.tasks:
            outcome = None
            if (task.kind, task.reason, task.subject_ref) in new_ones:
                outcome = "replaced"
            elif task.kind == "gap" and task.reason not in seen.gaps:
                outcome = "cleared"
            if outcome is not None:
                conn.execute(
                    _CLOSE, dict(event=key, outcome=outcome, task=task.task_id)
                )
        for new in request.tasks:
            conn.execute(
                _ADD_TASK,
                dict(
                    **base,
                    kind=new.kind,
                    reason=new.reason,
                    subject=new.subject_ref,
                    owner=new.owner_id,
                    due=new.due_at,
                ),
            )

    payload = {
        "service_date": day.isoformat(),
        "shift_code": shift,
        **request.model_dump(mode="json"),
    }
    for _ in range(TRIES):
        looked = _see(
            access, binding, day, shift, request.recipe_id, request.staff, fresh=True
        )
        try:
            receipt, created = run_command(
                access, subject, binding, key, "shift.checked", request.checked_at,
                payload, partial(write, looked),
            )  # fmt: skip
            break
        except _Moved:
            continue
    else:
        raise Refused(409, "stale_check", retry="after_refresh")
    view = _see(access, binding, day, shift)
    return Checked(CheckResult(receipt=to_receipt(receipt), shift=view), created)


def close_task(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    task_id: UUID,
    request: CloseTaskRequest,
) -> Closed:
    access.read(subject, binding, "handover.close")
    # Ask now, so that no database lock waits for the relationship service.
    clinical = access.policy.allows(binding, "handover.close_clinical") is True

    def write(conn: Connection) -> None:
        task = conn.execute(
            text("""SELECT kind, closed_event_id FROM public.handover_task
                    WHERE id = :task FOR UPDATE"""),
            {"task": task_id},
        ).one_or_none()
        if task is None:
            raise Refused(404, "not_found")
        if task.kind == "clinical" and not clinical:
            raise Refused(403, "clinical_only")
        if task.closed_event_id is not None:
            raise Refused(409, "already_closed", retry="after_refresh")
        if task.kind == "gap":
            raise Refused(409, "gap_open")
        conn.execute(_CLOSE, dict(event=key, outcome=request.outcome, task=task_id))

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "handover.task_closed",
        request.closed_at,
        {"task_id": str(task_id), **request.model_dump(mode="json")},
        write,
    )
    return Closed(
        CloseTaskResult(receipt=to_receipt(receipt), task_id=task_id), created
    )
