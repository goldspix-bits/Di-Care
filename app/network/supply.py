"""Read stock and machines at every centre, and find the sessions of one lot."""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, fields
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, text

from app.identity.access import Access, Binding
from app.network import rules, service
from app.network.contracts import (
    ExpiringLot,
    LotAt,
    LotSearch,
    Machine,
    NetworkSupply,
    Period,
    SupplyCentre,
    SupplyFigures,
    SupplyItem,
    SupplyTrend,
    UnsureLot,
)
from app.network.service import PLACE, each_centre, each_part, still_true
from app.stock.availability.service import stock_at
from app.stock.issue.service import load_kits

SOON_DAYS = 90
USE_DAYS = 28
MACHINE_DAYS = 90
_BOOKED = text("""
    SELECT (r.payload->>'service_date')::date AS day,
           count(*) FILTER (WHERE s.state <> 'cancelled') AS sessions,
           bool_or(s.state IN ('completed', 'shortened')) AS care
    FROM public.care_session s
    JOIN public.import_row r ON (r.operator_id, r.batch_id, r.line)
         = (s.operator_id, s.batch_id, s.line)
    WHERE (r.payload->>'service_date')::date BETWEEN :first AND :today
    GROUP BY 1
""")
_MOVED = text("""
    SELECT l.item_id, l.id AS lot_id, l.expiry,
           timezone(w.timezone, m.created_at)::date AS day,
           sum(m.qty_signed) AS moved,
           coalesce(-sum(m.qty_signed) FILTER (WHERE m.session_id IS NOT NULL), 0) AS used
    FROM public.stock_movement m
    JOIN public.site w ON (w.operator_id, w.id) = (m.operator_id, m.site_id)
    JOIN public.stock_lot l ON (l.operator_id, l.site_id, l.entity_key, l.id)
         = (m.operator_id, m.site_id, m.entity_key, m.lot_id)
    GROUP BY 1, 2, 3, 4
""")
_COSTS = text("""
    SELECT DISTINCT ON (l.item_id) l.item_id, c.unit_cost_minor AS cost, c.currency
    FROM public.count_line c
    JOIN public.stock_lot l ON (l.operator_id, l.site_id, l.entity_key, l.id)
         = (c.operator_id, c.site_id, c.entity_key, c.lot_id)
    WHERE c.unit_cost_minor IS NOT NULL
    ORDER BY l.item_id, c.created_at DESC, c.id DESC
""")
_REPAIRS = text("""
    SELECT timezone(w.timezone, o.occurred_at)::date AS day, count(*) AS n,
           count(*) FILTER (WHERE o.occurred_at <= f.due_at) AS in_time
    FROM public.asset_fault f
    JOIN public.site w ON (w.operator_id, w.id) = (f.operator_id, f.site_id)
    JOIN public.observation o
      ON (o.operator_id, o.event_id) = (f.operator_id, f.return_event_id)
    WHERE f.station_id IS NOT NULL AND o.occurred_at >= f.opened_at
      AND timezone(w.timezone, o.occurred_at)::date >= :first
    GROUP BY 1
""")
# A lot on hold cannot be issued or sent. An expired one is not also called held.
_HELD = text("""
    SELECT lot_id FROM public.stock_hold WHERE lift_event_id IS NULL
""")
# Nobody can be sure of the balance of these lots since their last count. The view of
# the stock has the same rule, but shows a lot on hold or an expired one only as that.
_DISPUTED = text("""
    SELECT last.lot_id FROM (
        SELECT DISTINCT ON (c.lot_id) c.*, p.cutoff
        FROM public.count_line c
        JOIN public.count_snapshot p ON (p.operator_id, p.site_id, p.entity_key, p.id)
             = (c.operator_id, c.site_id, c.entity_key, c.snapshot_id)
        WHERE CAST(:code AS text) IS NULL OR EXISTS (
            SELECT FROM public.stock_lot l
            WHERE (l.operator_id, l.site_id, l.entity_key, l.id)
                  = (c.operator_id, c.site_id, c.entity_key, c.lot_id)
              AND l.lot_code = :code)
        ORDER BY c.lot_id, p.cutoff DESC, c.created_at DESC, c.id DESC
    ) last
    LEFT JOIN public.variance_case v
      ON (v.operator_id, v.site_id, v.entity_key, v.line_id)
         = (last.operator_id, last.site_id, last.entity_key, last.id)
    CROSS JOIN LATERAL (
        SELECT count(*) FILTER (WHERE m.kind <> 'adjustment') AS moved,
               coalesce(sum(m.qty_signed) FILTER (WHERE m.kind <> 'adjustment'), 0)
                   AS qty,
               coalesce(sum(m.qty_signed) FILTER (WHERE m.kind = 'adjustment'), 0)
                   AS corrected
        FROM public.stock_movement m
        LEFT JOIN public.observation o
          ON (o.operator_id, o.event_id) = (m.operator_id, m.event_id)
        WHERE (m.operator_id, m.site_id, m.entity_key, m.lot_id)
              = (last.operator_id, last.site_id, last.entity_key, last.lot_id)
          AND (m.kind = 'adjustment'
               OR least(o.occurred_at, m.created_at) <= last.cutoff)
          AND NOT EXISTS (
              SELECT FROM public.snapshot_movement k
              WHERE (k.operator_id, k.site_id, k.entity_key, k.snapshot_id,
                     k.movement_id)
                    = (m.operator_id, m.site_id, m.entity_key, last.snapshot_id, m.id))
    ) late
    WHERE v.state = 'open' OR v.id IS NOT NULL AND late.moved > 0
       -- Too little for a review, but the balance is not what they counted.
       OR v.id IS NULL AND last.expected + late.qty <> last.observed
       OR late.corrected <> CASE WHEN v.id IS NULL THEN 0
                            ELSE last.observed - last.expected END
""")
_MACHINES = text("""
    SELECT n.name, count(*) AS faults, count(o.event_id) AS repairs,
           coalesce(sum(extract(epoch FROM o.occurred_at - f.opened_at)) / 3600, 0)
               AS hours,
           min(f.opened_at) FILTER (WHERE f.return_event_id IS NULL) AS open_since,
           min(f.due_at) FILTER (WHERE f.return_event_id IS NULL) AS due_at
    FROM public.asset_fault f
    LEFT JOIN public.asset_name n
      ON (n.operator_id, n.site_id, n.entity_key, n.asset_id)
         = (f.operator_id, f.site_id, f.entity_key, f.asset_id)
    LEFT JOIN public.observation o
      ON (o.operator_id, o.event_id) = (f.operator_id, f.return_event_id)
    WHERE f.opened_at >= :since OR f.return_event_id IS NULL
    GROUP BY f.asset_id, n.name
    ORDER BY min(f.opened_at) FILTER (WHERE f.return_event_id IS NULL) NULLS LAST,
             4 DESC, 2 DESC, n.name
""")
# A session used the lot if the kit took from it, or if a dialyzer of it was used.
# A dialyzer leaves the stock only once, so its later uses come from the scans.
_LOT = text("""
    SELECT i.code AS item_code, i.base_unit, a.expiry, a.status, a.on_hand,
           EXISTS (
               SELECT FROM public.stock_hold h
               WHERE (h.operator_id, h.site_id, h.entity_key, h.lot_id)
                     = (a.operator_id, a.site_id, a.entity_key, a.lot_id)
                 AND h.lift_event_id IS NULL) AS on_hold,
           coalesce(a.on_hand < 0, true) OR a.lot_id = ANY(:disputed) AS amount_unknown,
           u.sessions, u.patients, u.first_day, u.last_day
    FROM public.lot_availability a
    JOIN public.stock_item i ON (i.operator_id, i.site_id, i.entity_key, i.id)
         = (a.operator_id, a.site_id, a.entity_key, a.item_id)
    CROSS JOIN LATERAL (
        SELECT count(*) AS sessions, count(DISTINCT s.patient_ref) AS patients,
               min(d.day) AS first_day, max(d.day) AS last_day
        FROM (
            SELECT m.session_id FROM public.stock_movement m
            WHERE (m.operator_id, m.site_id, m.entity_key, m.lot_id)
                  = (a.operator_id, a.site_id, a.entity_key, a.lot_id)
              AND m.session_id IS NOT NULL AND m.kind <> 'waste'
            UNION
            SELECT x.session_id FROM public.serial_use x
            JOIN public.serial_unit t ON (t.operator_id, t.site_id, t.entity_key, t.id)
                 = (x.operator_id, x.site_id, x.entity_key, x.serial_id)
            WHERE (t.operator_id, t.site_id, t.entity_key, t.lot_id)
                  = (a.operator_id, a.site_id, a.entity_key, a.lot_id)
        ) k
        JOIN public.care_session s ON s.id = k.session_id
        JOIN public.import_row r ON (r.operator_id, r.batch_id, r.line)
             = (s.operator_id, s.batch_id, s.line)
        JOIN public.site w ON (w.operator_id, w.id) = (s.operator_id, s.site_id)
        LEFT JOIN public.session_event e
          ON (e.operator_id, e.site_id, e.entity_key, e.session_id)
             = (s.operator_id, s.site_id, s.entity_key, s.id) AND e.kind = 'started'
        CROSS JOIN LATERAL (
            SELECT coalesce(timezone(w.timezone, e.observed_at)::date,
                            (r.payload->>'service_date')::date) AS day
        ) d
    ) u
    WHERE a.lot_code = :code ORDER BY i.code
""")


@dataclass
class Tally:
    stock_days: int = 0
    short_days: int = 0
    repairs: int = 0
    repairs_in_time: int = 0

    def add(self, other: "Tally") -> None:
        for one in fields(self):
            setattr(self, one.name, getattr(self, one.name) + getattr(other, one.name))


def _sum(tallies: Iterable[Tally]) -> SupplyFigures:
    total = Tally()
    for tally in tallies:
        total.add(tally)
    return SupplyFigures(**vars(total))


def essential(kits: Iterable[Any]) -> dict[Any, Decimal]:
    """The items of every kit, each with the least that a session needs."""
    each = [
        {line.item_id: Decimal(line.quantity) for line in kit.components}
        for kit in kits
    ]
    if not each:
        return {}
    return {
        item: min(kit[item] for kit in each)
        for item in each[0]
        if all(item in kit for kit in each)
    }


def short_on(
    moves: Sequence[Any], needs: dict[date, int], each: Decimal
) -> dict[date, bool]:
    """Whether the stock at the start of a day covered its bookings.

    A day counts from the one after the first delivery of the item. Lots that had
    expired by then are left out.
    """
    began = min((move.day for move in moves), default=None)
    found: dict[date, bool] = {}
    for day, sessions in needs.items():
        if began is None or day <= began or not sessions:
            continue
        there = sum(
            (
                move.moved
                for move in moves
                if move.day < day and (move.expiry is None or move.expiry >= day)
            ),
            Decimal(0),
        )
        found[day] = there < sessions * each
    return found


def expiring_soon(
    items: Iterable[Any],
    costs: dict[Any, Any],
    disputed: set[Any],
    today: date,
    held: set[Any] | None = None,
) -> tuple[list[ExpiringLot], list[UnsureLot]]:
    """What expires soon, and the lots of which nobody can be sure.

    `held` is every lot with an open hold. An expired lot is not marked held by
    its status, so the hold has to be named here.
    """
    on_hold = held or set()
    found: list[ExpiringLot] = []
    unsure: list[UnsureLot] = []
    for item in items:
        cost = costs.get(item.item_id)
        for lot in item.lots:
            if lot.expiry and lot.expiry > today + timedelta(days=SOON_DAYS):
                continue
            quantity = Decimal(lot.on_hand or 0)
            if (
                lot.status == "unknown"
                or lot.expiry is None
                or lot.on_hand is None
                or quantity < 0
                or lot.lot_id in disputed
            ):
                unsure.append(
                    UnsureLot(
                        item_code=item.code, lot_code=lot.lot_code, expiry=lot.expiry
                    )
                )
                continue
            kept = lot.status == "held" or lot.lot_id in on_hold
            if quantity <= 0:
                continue
            found.append(
                ExpiringLot(
                    item_code=item.code,
                    base_unit=item.base_unit,
                    lot_code=lot.lot_code,
                    expiry=lot.expiry,
                    quantity=quantity,
                    value_minor=None if cost is None else round(quantity * cost.cost),
                    currency=None if cost is None else cost.currency,
                    on_hold=kept,
                )
            )
    found.sort(key=lambda one: (one.expiry, one.item_code, one.lot_code))
    return found, unsure


@dataclass
class Part:
    """What one centre gives to the page."""

    centre: SupplyCentre
    weeks: list[Tally]
    months: list[Tally]


def read_supply(access: Access, subject: str, binding: Binding) -> NetworkSupply:
    clock, parts, clocks = each_part(access, subject, binding, part)
    page = combine(parts, clock).model_copy(
        update={"waiting": len(clocks) - 1 - len(parts)}
    )
    still_true(access, subject, binding, page.centres, clocks)
    return page


def combine(found: Iterable[Part], clock: Any) -> NetworkSupply:
    weeks, months = rules.weeks(clock.today), rules.months(clock.today)
    parts = sorted(found, key=lambda one: one.centre.name.casefold())

    def total(
        each: list[list[Tally]], periods: tuple[Period, ...]
    ) -> tuple[SupplyFigures, ...]:
        return tuple(_sum(one[n] for one in each) for n in range(len(periods)))

    return NetworkSupply(
        as_of=clock.now,
        weeks=weeks,
        months=months,
        total=SupplyTrend(
            weeks=total([one.weeks for one in parts], weeks),
            months=total([one.months for one in parts], months),
        ),
        centres=tuple(one.centre for one in parts),
    )


def _gather(days: dict[date, Tally], periods: Sequence[Period]) -> list[Tally]:
    found = []
    for period in periods:
        total = Tally()
        for day, tally in days.items():
            if period.start <= day <= period.end:
                total.add(tally)
        found.append(total)
    return found


def part(conn: Connection, binding: Binding, clock: Any) -> Part:
    weeks, months = rules.weeks(clock.today), rules.months(clock.today)
    today: date = clock.today
    first = min(weeks[0].start, months[0].start)
    booked = conn.execute(_BOOKED, {"first": first, "today": today}).all()
    needs = {row.day: row.sessions for row in booked}
    recent = today - timedelta(days=USE_DAYS)
    care_days = sum(row.care for row in booked if recent <= row.day < today)
    moves: defaultdict[Any, list[Any]] = defaultdict(list)
    for row in conn.execute(_MOVED):
        moves[row.item_id].append(row)
    wanted = essential(load_kits(conn).kits)
    short = {item: short_on(moves[item], needs, wanted[item]) for item in wanted}
    days: defaultdict[date, Tally] = defaultdict(Tally)
    for day in {day for one in short.values() for day in one}:
        days[day].stock_days = 1
        days[day].short_days = int(any(one.get(day, False) for one in short.values()))
    for row in conn.execute(_REPAIRS, {"first": first}):
        days[row.day].repairs, days[row.day].repairs_in_time = row.n, row.in_time
    by_week, by_month = _gather(days, weeks), _gather(days, months)

    costs = {row.item_id: row for row in conn.execute(_COSTS)}
    items = []
    stock = stock_at(conn, binding.scope.site_id).items
    for item in stock:
        items.append(
            SupplyItem(
                code=item.code,
                base_unit=item.base_unit,
                usable=None if item.usable is None else Decimal(item.usable),
                used=sum(
                    (m.used for m in moves[item.item_id] if recent <= m.day < today),
                    Decimal(0),
                ),
                care_days=care_days,
                essential=item.item_id in wanted,
                short_days=sum(
                    late
                    for day, late in short.get(item.item_id, {}).items()
                    if recent <= day < today
                ),
            )
        )
    expiring, unsure = expiring_soon(
        stock,
        costs,
        set(conn.execute(_DISPUTED, {"code": None}).scalars()),
        today,
        set(conn.execute(_HELD).scalars()),
    )
    place = conn.execute(PLACE).one()
    centre = SupplyCentre(
        site_id=binding.scope.site_id,
        entity_id=binding.scope.entity_id,
        name=place.name,
        today=today,
        trend=SupplyTrend(
            weeks=tuple(_sum([one]) for one in by_week),
            months=tuple(_sum([one]) for one in by_month),
        ),
        items=tuple(items),
        expiring=tuple(expiring),
        expiring_unknown=tuple(unsure),
        machines=tuple(
            Machine(
                name=row.name,
                faults=row.faults,
                repairs=row.repairs,
                repair_hours=round(row.hours, 1),
                open_since=row.open_since,
                due_at=row.due_at,
            )
            for row in conn.execute(
                _MACHINES, {"since": clock.now - timedelta(days=MACHINE_DAYS)}
            )
        ),
    )
    return Part(centre, by_week, by_month)


def _lots(conn: Connection, code: str) -> Sequence[Any]:
    disputed: list[Any] = list(conn.execute(_DISPUTED, {"code": code}).scalars())
    return conn.execute(_LOT, {"code": code, "disputed": disputed}).mappings().all()


def find_lot(access: Access, subject: str, binding: Binding, code: str) -> LotSearch:
    """Each centre that has the lot, with the number of sessions that used it."""
    clock, scopes = each_centre(access, subject, binding)
    wanted = code.strip()
    found, clocks = [], [clock]
    for conn, other in scopes:
        clocks.append(conn.execute(service.NOW, {"at": clock.now}).one())
        found += [
            LotAt(
                site_id=other.scope.site_id,
                entity_id=other.scope.entity_id,
                name=conn.execute(PLACE).one().name,
                **row,
            )
            for row in _lots(conn, wanted)
        ]
    still_true(access, subject, binding, found, clocks)
    return LotSearch(
        as_of=clock.now,
        lot_code=wanted,
        found=tuple(
            sorted(found, key=lambda one: (one.name.casefold(), one.item_code))
        ),
    )
