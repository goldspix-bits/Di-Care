"""Read care, people and safety at every centre. It counts, and names nobody."""

from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field, fields
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import Connection, text

from app.identity.access import Access, Binding
from app.monthly.service import DEFINITIONS, records_at
from app.network import capacity, rules
from app.network.capacity import Capacity
from app.network.causes import cause
from app.network.contracts import (
    CareCentre,
    CareFigures,
    CareTrend,
    CauseCount,
    NetworkCare,
    Period,
)
from app.network.service import PLACE, each_part, still_true

FULL_MINUTES = 240
# The guideline of the national programme allows five uses.
MOST_USES = 5
_LOST = ("missed", "shortened", "cancelled")
# Each session on the same day as in the other figures of the head office.
_SESSIONS = text("""
    SELECT s.patient_ref, s.state, coalesce(b.day, r.day) AS day, r.day AS booked_day,
           r.shift, x.reason, extract(epoch FROM x.observed_at - b.observed_at) / 60 AS minutes,
           f.state AS followed, f.created_at <= f.due_at AS in_time,
           f.created_at >= x.created_at AS after_loss
    FROM public.care_session s
    JOIN LATERAL (
        SELECT (i.payload->>'service_date')::date AS day,
               i.payload->>'shift_code' AS shift
        FROM public.import_row i
        WHERE (i.operator_id, i.batch_id, i.line) = (s.operator_id, s.batch_id, s.line)
    ) r ON true
    LEFT JOIN LATERAL (
        SELECT e.observed_at, timezone(w.timezone, e.observed_at)::date AS day
        FROM public.session_event e
        JOIN public.site w ON (w.operator_id, w.id) = (e.operator_id, e.site_id)
        WHERE (e.operator_id, e.site_id, e.entity_key, e.session_id)
              = (s.operator_id, s.site_id, s.entity_key, s.id) AND e.kind = 'started'
    ) b ON true
    LEFT JOIN public.session_event x
      ON (x.operator_id, x.site_id, x.entity_key, x.session_id)
         = (s.operator_id, s.site_id, s.entity_key, s.id)
     AND x.kind IN ('completed', 'shortened', 'cancelled', 'missed')
    LEFT JOIN LATERAL (
        SELECT f.state, f.created_at, f.due_at
        FROM public.incident_booking k
        JOIN public.follow_up f ON (f.operator_id, f.site_id, f.entity_key, f.link_id)
             = (k.operator_id, k.site_id, k.entity_key, k.id)
        WHERE (k.operator_id, k.site_id, k.entity_key, k.booking_id)
              = (s.operator_id, s.site_id, s.entity_key, s.booking_id)
        ORDER BY k.created_at DESC, f.revision DESC LIMIT 1
    ) f ON true
    WHERE coalesce(b.day, r.day) BETWEEN :first AND :last
""")
_SHIFTS = text("""
    SELECT DISTINCT ON (service_date, shift_code) service_date AS day,
           staff_present AS present, staff_needed AS needed
    FROM public.shift_check WHERE service_date BETWEEN :first AND :last
    ORDER BY service_date, shift_code, revision DESC
""")
# A day is complete when each check of each loop has a reading.
_WATER = text("""
    SELECT timezone(w.timezone, r.captured_at)::date AS day,
           count(DISTINCT (c.loop_id, c.kind)) AS checks, count(*) AS readings,
           count(*) FILTER (WHERE r.value > c.maximum) AS over
    FROM public.loop_check c
    JOIN public.asset_meter m ON (m.operator_id, m.site_id, m.entity_key, m.loop_id, m.kind)
         = (c.operator_id, c.site_id, c.entity_key, c.loop_id, c.kind)
    JOIN public.asset_reading r ON (r.operator_id, r.site_id, r.entity_key, r.meter_id)
         = (m.operator_id, m.site_id, m.entity_key, m.id)
    JOIN public.site w ON (w.operator_id, w.id) = (r.operator_id, r.site_id)
    WHERE r.review IS NULL AND r.unit = c.unit
      AND c.revision = (SELECT max(p.revision) FROM public.loop_policy p
                        WHERE p.loop_id = c.loop_id)
      AND timezone(w.timezone, r.captured_at)::date >= :first
    GROUP BY 1
""")
_CHECKS = text("""
    SELECT count(*) FROM public.loop_check c
    WHERE c.revision = (SELECT max(p.revision) FROM public.loop_policy p
                        WHERE p.loop_id = c.loop_id)
""")
_HOLDS = text("""
    SELECT timezone(w.timezone, h.opened_at)::date AS day,
           extract(epoch FROM o.occurred_at - h.opened_at) / 3600 AS hours
    FROM public.loop_hold h
    JOIN public.site w ON (w.operator_id, w.id) = (h.operator_id, h.site_id)
    LEFT JOIN public.observation o
      ON (o.operator_id, o.event_id) = (h.operator_id, h.release_event_id)
    WHERE timezone(w.timezone, h.opened_at)::date >= :first
""")
_REPAIRS = text("""
    SELECT timezone(w.timezone, o.occurred_at)::date AS day, count(*) AS n,
           sum(extract(epoch FROM o.occurred_at - f.opened_at)) / 3600 AS hours
    FROM public.asset_fault f
    JOIN public.site w ON (w.operator_id, w.id) = (f.operator_id, f.site_id)
    JOIN public.observation o
      ON (o.operator_id, o.event_id) = (f.operator_id, f.return_event_id)
    WHERE f.station_id IS NOT NULL AND o.occurred_at >= f.opened_at
      AND timezone(w.timezone, o.occurred_at)::date >= :first
    GROUP BY 1
""")
_USES = text("""
    SELECT timezone(w.timezone, o.occurred_at)::date AS day, count(*) AS uses,
           count(*) FILTER (WHERE u.use_no > 1) AS reuses,
           count(*) FILTER (WHERE u.use_no > :most) AS over
    FROM public.serial_use u
    JOIN public.site w ON (w.operator_id, w.id) = (u.operator_id, u.site_id)
    JOIN public.observation o ON (o.operator_id, o.event_id) = (u.operator_id, u.event_id)
    WHERE timezone(w.timezone, o.occurred_at)::date >= :first GROUP BY 1
""")
_TESTS = text("""
    SELECT timezone(w.timezone, t.created_at)::date AS day, count(*) AS tests,
           count(*) FILTER (WHERE NOT t.passed) AS failed
    FROM public.reuse_release t
    JOIN public.site w ON (w.operator_id, w.id) = (t.operator_id, t.site_id)
    WHERE timezone(w.timezone, t.created_at)::date >= :first GROUP BY 1
""")


@dataclass
class Tally:
    """One day, one period or many centres."""

    booked: int = 0
    delivered: int = 0
    shortened: int = 0
    missed: int = 0
    cancelled: int = 0
    timed: int = 0
    four_hours: int = 0
    minutes: Decimal = Decimal(0)
    patient_weeks: int = 0
    patient_weeks_three: int = 0
    lost: int = 0
    followed: int = 0
    closed: int = 0
    closed_in_time: int = 0
    rebooked: int = 0
    shifts: int = 0
    shifts_counted: int = 0
    shifts_short: int = 0
    staff_present: int = 0
    staff_needed: int = 0
    care_days: int = 0
    water_days: int = 0
    water_readings: int = 0
    water_over: int = 0
    holds: int = 0
    holds_released: int = 0
    hold_hours: Decimal = Decimal(0)
    station_hours: Decimal = Decimal(0)
    fault_hours: Decimal = Decimal(0)
    repairs: int = 0
    repair_hours: Decimal = Decimal(0)
    uses: int = 0
    reuses: int = 0
    uses_over_five: int = 0
    reuse_tests: int = 0
    reuse_tests_failed: int = 0
    causes: Counter[tuple[str, str]] = field(default_factory=Counter)
    # The persons of one centre, only until `gather` has counted them. A visitor at
    # two centres counts at both, and so does a patient of two entities at one site.
    patients: int = 0
    patients_missed: int = 0
    people: set[Any] = field(default_factory=set)
    people_missed: set[Any] = field(default_factory=set)

    def add(self, other: "Tally") -> None:
        for one in fields(self):
            mine, more = getattr(self, one.name), getattr(other, one.name)
            if isinstance(mine, (set, Counter)):
                mine.update(more)
            else:
                setattr(self, one.name, mine + more)


def figures(tallies: Iterable[Tally], sites: int | None = None) -> CareFigures:
    """Each tally is one centre. A total says how many `sites` have a booking."""
    total, centres = Tally(), 0
    for tally in tallies:
        total.add(tally)
        centres += tally.booked > 0
    centres = centres if sites is None else sites
    plain: dict[str, Any] = {}
    for one in fields(total):
        value = getattr(total, one.name)
        if one.name == "minutes":
            plain["minutes"] = round(value)
        elif isinstance(value, Decimal):
            plain[one.name] = round(value, 1)
        elif isinstance(value, int):
            plain[one.name] = value
    return CareFigures(
        **plain,
        centres=centres,
        causes=tuple(
            CauseCount(state=cast(Any, state), cause=cast(Any, why), count=count)
            for (state, why), count in sorted(
                total.causes.items(), key=lambda one: (-one[1], one[0])
            )
        ),
    )


def gather(days: dict[date, Tally], periods: Sequence[Period]) -> list[Tally]:
    found = []
    for period in periods:
        total = Tally()
        for day, tally in days.items():
            if period.start <= day <= period.end:
                total.add(tally)
        total.patients = len(total.people)
        total.patients_missed = len(total.people_missed)
        total.people, total.people_missed = set(), set()
        found.append(total)
    return found


@dataclass
class Part:
    """What one centre gives to the page."""

    centre: CareCentre
    weeks: list[Tally]
    months: list[Tally]
    capacity: Capacity


def read_care(access: Access, subject: str, binding: Binding) -> NetworkCare:
    """The same centres as in the other view, each under its own assignment."""
    clock, parts, clocks = each_part(access, subject, binding, part)
    page = combine(parts, clock).model_copy(
        update={"waiting": len(clocks) - 1 - len(parts)}
    )
    still_true(access, subject, binding, page.centres, clocks)
    return page


def part(conn: Connection, binding: Binding, clock: Any) -> Part:
    weeks, months = rules.weeks(clock.today), rules.months(clock.today)
    place = conn.execute(PLACE).one()
    has = capacity.stations(conn)
    faults = capacity.faults(conn, min(weeks[0].start, months[0].start))
    days = _days(conn, weeks, months, clock, len(has), faults)
    care = frozenset(day for day, one in days.items() if one.delivered)
    typed = records_at(conn, [one.start for one in months])
    by_week, by_month = gather(days, weeks), gather(days, months)
    centre = CareCentre(
        site_id=binding.scope.site_id,
        entity_id=binding.scope.entity_id,
        name=place.name,
        stations=len(has),
        trend=CareTrend(
            weeks=tuple(figures([one]) for one in by_week),
            months=tuple(figures([one]) for one in by_month),
        ),
        typed=tuple(typed.get(one.start) for one in months),
    )
    shared = Capacity(
        binding.scope.site_id, has, care, faults, clock.today, Decimal(clock.hours)
    )
    return Part(centre, by_week, by_month, shared)


def combine(found: Iterable[Part], clock: Any) -> NetworkCare:
    weeks, months = rules.weeks(clock.today), rules.months(clock.today)
    parts = sorted(found, key=lambda one: one.centre.name.casefold())
    # A station of two entities at one site is one station of the total.
    twice = {
        day: Tally(station_hours=-one.station_hours, fault_hours=-one.fault_hours)
        for day, one in capacity.counted_twice((one.capacity for one in parts)).items()
    }

    def total(
        each: list[list[Tally]], periods: tuple[Period, ...]
    ) -> Iterator[CareFigures]:
        for n, less in enumerate(gather(twice, periods)):
            tallies = [one[n] for one in each]
            sites = {
                one.centre.site_id
                for one, tally in zip(parts, tallies, strict=True)
                if tally.booked
            }
            yield figures([*tallies, less], len(sites))

    return NetworkCare(
        as_of=clock.now,
        definitions=DEFINITIONS,
        weeks=weeks,
        months=months,
        total=CareTrend(
            weeks=tuple(total([one.weeks for one in parts], weeks)),
            months=tuple(total([one.months for one in parts], months)),
        ),
        centres=tuple(one.centre for one in parts),
    )


def _days(
    conn: Connection,
    weeks: tuple[Period, ...],
    months: tuple[Period, ...],
    clock: Any,
    stations: int,
    faults: dict[date, capacity.Spans],
) -> dict[date, Tally]:
    first, last = min(weeks[0].start, months[0].start), months[-1].end
    days: defaultdict[date, Tally] = defaultdict(Tally)
    _sessions(conn, first, last, clock.today, days)
    for row in conn.execute(_SHIFTS, {"first": first, "last": last}):
        if row.present is not None and row.needed is not None:
            day = days[row.day]
            day.shifts_counted += 1
            day.shifts_short += row.present < row.needed
            day.staff_present += row.present
            day.staff_needed += row.needed
    since = {"first": first}
    checks: int = conn.execute(_CHECKS).scalar_one()
    for row in conn.execute(_WATER, since):
        day = days[row.day]
        day.water_readings, day.water_over = row.readings, row.over
        day.water_days = int(day.care_days and 0 < checks <= row.checks)
    for row in conn.execute(_HOLDS, since):
        day = days[row.day]
        day.holds += 1
        if row.hours is not None:
            day.holds_released += 1
            day.hold_hours += max(row.hours, Decimal(0))
    for one, spans in faults.items():
        days[one].fault_hours = capacity.hours(spans)
    for row in conn.execute(_REPAIRS, since):
        days[row.day].repairs, days[row.day].repair_hours = row.n, row.hours
    for row in conn.execute(_USES, {**since, "most": MOST_USES}):
        day = days[row.day]
        day.uses, day.reuses, day.uses_over_five = row.uses, row.reuses, row.over
    for row in conn.execute(_TESTS, since):
        days[row.day].reuse_tests = row.tests
        days[row.day].reuse_tests_failed = row.failed
    # Stations count from the first care, on every day of the calendar.
    began = min((day for day, one in days.items() if one.delivered), default=None)
    while began is not None and began < clock.today:
        days[began].station_hours = Decimal(24 * stations)
        began += timedelta(days=1)
    if began == clock.today:
        days[began].station_hours = stations * Decimal(clock.hours)
    return days


def count_follow_up(
    day: Tally, state: str | None, after_the_loss: bool, in_time: bool
) -> None:
    """Whether the latest follow-up of a booking settles this loss.

    One that is still open counts. One that was closed before the loss does not.
    """
    if state is None:
        return
    if state not in ("open", "proposed") and not after_the_loss:
        return
    day.followed += 1
    day.rebooked += state == "rebooked"
    if state not in ("open", "proposed"):
        day.closed += 1
        day.closed_in_time += in_time


def _sessions(
    conn: Connection,
    first: date,
    last: date,
    today: date,
    days: defaultdict[date, Tally],
) -> None:
    shifts: set[tuple[date, str]] = set()
    week: Counter[tuple[date, Any]] = Counter()
    for row in conn.execute(_SESSIONS, {"first": first, "last": last}):
        day, person = days[row.day], row.patient_ref
        day.booked += 1
        day.people.add(person)
        shifts.add((row.booked_day, row.shift))
        week[row.booked_day - timedelta(days=row.booked_day.weekday()), person] += 1
        if row.state in ("completed", "shortened"):
            day.delivered += 1
            day.care_days = 1
            if row.minutes is not None:
                day.timed += 1
                day.minutes += row.minutes
                day.four_hours += row.minutes >= FULL_MINUTES
        if row.state not in _LOST:
            continue
        setattr(day, row.state, getattr(day, row.state) + 1)
        day.causes[row.state, cause(row.reason)] += 1
        if row.state == "missed":
            day.people_missed.add(person)
        day.lost += 1
        count_follow_up(day, row.followed, bool(row.after_loss), bool(row.in_time))
    for booked, _ in shifts:
        days[booked].shifts += 1
    for (monday, _), bookings in week.items():
        # A week that still runs, or began before the first day, says nothing yet.
        if first <= monday and monday + timedelta(days=6) < today:
            days[monday].patient_weeks += 1
            days[monday].patient_weeks_three += bookings >= 3
