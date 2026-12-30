"""Compare what a day needs with what can be used, and list what is set aside."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, text

from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.stock.availability.service import exact, stock_at
from app.stock.issue.service import load_kits
from app.stock.planning.contracts import (
    DayPlan,
    KitNeed,
    LotHold,
    Need,
    Reservation,
    SetAside,
)
from app.stock.planning.matching import served

SHOWN = 200
_SESSIONS = """
    SELECT c.id FROM public.care_session c
    JOIN public.import_row r
      ON (r.operator_id, r.batch_id, r.line) = (c.operator_id, c.batch_id, c.line)
    WHERE c.state = 'draft' AND r.payload->>'service_date' = CAST(CAST(:day AS date) AS text)
"""
# Set aside for one of these sessions, so it is there for them.
_FOR_DAY = text(f"""
    WITH lots AS MATERIALIZED (SELECT * FROM public.lot_stock)
    -- What is missing in a lot is also missing for whom it was set aside.
    SELECT l.item_id, sum(greatest(
               l.on_hand - l.reserved - l.absent + s.qty, 0) - l.usable) AS qty
    FROM (
        SELECT operator_id, site_id, entity_key, lot_id, sum(qty) AS qty
        FROM public.stock_reservation
        WHERE cancel_event_id IS NULL AND expires_at > clock_timestamp()
          AND source_ref IN ({_SESSIONS})
        GROUP BY 1, 2, 3, 4
    ) s
    JOIN lots l
      ON (l.operator_id, l.site_id, l.entity_key, l.lot_id)
         = (s.operator_id, s.site_id, s.entity_key, s.lot_id)
    WHERE l.status = 'usable' AND (l.expiry IS NULL OR l.expiry >= CAST(:day AS date))
    GROUP BY l.item_id
""")
# A label that is ready for a use. One that belongs to a patient serves only their own
# sessions. Of new ones, a lot has no more than what is there, whatever its labels say and
# whoever they are for.
_DIALYZERS = text(f"""
    WITH lots AS MATERIALIZED (SELECT * FROM public.lot_stock), kept AS (
        SELECT operator_id, site_id, entity_key, lot_id, sum(qty) AS qty
        FROM public.stock_reservation
        WHERE cancel_event_id IS NULL AND expires_at > clock_timestamp()
          AND source_ref IN ({_SESSIONS})
        GROUP BY 1, 2, 3, 4
    ), ready AS (
        SELECT s.id, s.lot_id,
               s.lot_id IS NOT NULL AND u.patient_ref IS NULL AS new,
               coalesce(s.patient_ref, u.patient_ref) AS patient,
               floor(greatest(
                   l.on_hand - l.reserved - l.absent + coalesce(k.qty, 0), 0)) AS room
        FROM public.serial_unit s
        LEFT JOIN lots l
          ON (l.operator_id, l.site_id, l.entity_key, l.lot_id)
             = (s.operator_id, s.site_id, s.entity_key, s.lot_id)
        LEFT JOIN kept k
          ON (k.operator_id, k.site_id, k.entity_key, k.lot_id)
             = (s.operator_id, s.site_id, s.entity_key, s.lot_id)
        LEFT JOIN LATERAL (
            SELECT u.patient_ref FROM public.serial_use u
            WHERE (u.operator_id, u.site_id, u.entity_key, u.serial_id)
                  = (s.operator_id, s.site_id, s.entity_key, s.id) LIMIT 1
        ) u ON true
        WHERE s.state = 'AVAILABLE'
          AND (s.lot_id IS NULL
               OR l.status = 'usable' AND l.expiry >= CAST(:day AS date))
          -- The policy can have ended, or become stricter, since it was tested.
          AND CASE WHEN u.patient_ref IS NULL THEN true
              ELSE public.reuse_block(s.id, clock_timestamp()) IS NULL END
    )
    SELECT r.patient, r.lot_id, r.new, CAST(r.room AS bigint) AS room,
           count(*) AS labels, coalesce(b.sessions, 0) AS sessions
    FROM ready r
    LEFT JOIN (SELECT c.patient_ref, count(*) AS sessions FROM public.care_session c
               WHERE c.id IN ({_SESSIONS}) GROUP BY 1) b ON b.patient_ref = r.patient
    WHERE r.patient IS NULL OR b.sessions IS NOT NULL
    GROUP BY 1, 2, 3, 4, 6
""")
# Something that was set aside, or a lot, stopped counting since then.
_EXPIRED = text("""
    SELECT EXISTS (SELECT FROM public.stock_reservation
                   WHERE cancel_event_id IS NULL AND expires_at > :since
                     AND expires_at <= clock_timestamp())
        -- A lot also expires, when a new day begins at the centre.
        OR EXISTS (SELECT FROM public.site
                   WHERE (CAST(:since AS timestamptz) AT TIME ZONE timezone)::date
                         <> (clock_timestamp() AT TIME ZONE timezone)::date)
""")
_RESERVED = text("""
    SELECT s.id AS reservation_id, s.lot_id, i.code AS item_code, i.base_unit,
           l.lot_code, s.qty, s.expires_at, s.actor_id AS reserved_by
    FROM public.stock_reservation s
    JOIN public.stock_lot l ON (l.operator_id, l.site_id, l.entity_key, l.id)
        = (s.operator_id, s.site_id, s.entity_key, s.lot_id)
    JOIN public.stock_item i ON (i.operator_id, i.site_id, i.entity_key, i.id)
        = (l.operator_id, l.site_id, l.entity_key, l.item_id)
    WHERE s.cancel_event_id IS NULL AND s.expires_at > clock_timestamp()
    ORDER BY s.expires_at, s.id LIMIT :shown
""")
_HELD = text("""
    SELECT h.event_id AS hold_id, h.lot_id, i.code AS item_code, l.lot_code, h.reason,
           h.created_at AS held_at, h.actor_id AS held_by
    FROM public.stock_hold h
    JOIN public.stock_lot l ON (l.operator_id, l.site_id, l.entity_key, l.id)
        = (h.operator_id, h.site_id, h.entity_key, h.lot_id)
    JOIN public.stock_item i ON (i.operator_id, i.site_id, i.entity_key, i.id)
        = (l.operator_id, l.site_id, l.entity_key, l.item_id)
    WHERE h.lift_event_id IS NULL ORDER BY h.created_at, h.event_id LIMIT :shown
""")


def _short(needed: Decimal, usable: Decimal | None) -> str | None:
    return None if usable is None else exact(max(needed - usable, Decimal(0)))


def _expired(conn: Connection, since: datetime) -> bool:
    return bool(conn.scalar(_EXPIRED, {"since": since}))


def _ready(conn: Connection, values: dict[str, str]) -> int:
    """How many dialyzers the sessions of this day can have."""
    total = 0
    need: dict[UUID, int] = {}
    labels: dict[UUID, dict[UUID, int]] = {}
    room: dict[UUID, int] = {}
    rows = conn.execute(_DIALYZERS, values).all()
    # First what does not depend on others: used ones, and new ones for anybody.
    for row in rows:
        if row.patient is None:
            count = min(row.labels, row.room) if row.new else row.labels
            total += count
            if row.new:
                room[row.lot_id] = row.room - count
        else:
            need.setdefault(row.patient, row.sessions)
            if not row.new:
                used = min(row.labels, need[row.patient])
                need[row.patient] -= used
                total += used
    for row in rows:
        if row.patient is not None and row.new:
            labels.setdefault(row.patient, {})[row.lot_id] = row.labels
            room.setdefault(row.lot_id, row.room)
    return total + served(need, labels, room)


def read_plan(access: Access, subject: str, binding: Binding, day: date) -> DayPlan:
    """Counts sessions only. It never says who is booked."""
    access.read(subject, binding, "stock.read")
    # What is free and what is set aside belong to one moment.
    with scoped_transaction(access.engine, binding.scope, one_moment=True) as conn:
        values = {"day": day.isoformat()}
        sessions = len(conn.execute(text(_SESSIONS), values).all())
        # The rows stay as they were, but the clock goes on. Ask again if it ended a
        # reservation between these questions. Each ends once, so this ends too.
        while True:
            since = conn.scalar(text("SELECT clock_timestamp()"))
            stock = stock_at(conn, binding.scope.site_id, day)
            ready = _ready(conn, values)
            kept = {row.item_id: row.qty for row in conn.execute(_FOR_DAY, values)}
            if not _expired(conn, since):
                break
        kits = load_kits(conn).kits
    usable = {
        item.item_id: None
        if item.usable is None
        else Decimal(item.usable) + kept.get(item.item_id, 0)
        for item in stock.items
    }

    def need(item: str, unit: str, needed: Decimal, there: Decimal | None) -> Need:
        return Need(
            item_code=item,
            base_unit=unit,
            needed=exact(needed),
            usable=None if there is None else exact(there),
            short=_short(needed, there),
        )

    return DayPlan(
        day=day,
        sessions=sessions,
        kits=tuple(
            KitNeed(
                code=kit.code,
                revision=kit.revision,
                lines=tuple(
                    need(
                        line.item_code,
                        line.base_unit,
                        Decimal(line.quantity) * sessions,
                        usable.get(line.item_id),
                    )
                    for line in kit.components
                ),
            )
            for kit in kits
        ),
        dialyzers_ready=ready,
        dialyzers_short=max(sessions - ready, 0),
    )


def read_set_aside(access: Access, subject: str, binding: Binding) -> SetAside:
    access.read(subject, binding, "stock.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        reserved = conn.execute(_RESERVED, {"shown": SHOWN}).mappings().all()
        held = conn.execute(_HELD, {"shown": SHOWN}).mappings().all()
    return SetAside(
        reservations=tuple(
            Reservation(
                **{k: v for k, v in row.items() if k != "qty"},
                quantity=exact(row["qty"]),
            )
            for row in reserved
        ),
        holds=tuple(LotHold(**row) for row in held),
    )
