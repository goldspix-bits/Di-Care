"""Stations are places in a room. Two billing entities of one site can share them.

Each entity counts every station that it uses. A total over both counts a shared one
once, so `counted_twice` says what to take away from the sum.
"""

from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

Spans = dict[UUID, list[tuple[datetime, datetime]]]
_STATIONS = text("SELECT DISTINCT station_id FROM public.centre_station")
_FAULTS = text("""
    SELECT f.station_id, f.opened_at, coalesce(o.occurred_at, clock_timestamp()) AS until,
           w.timezone
    FROM public.asset_fault f
    JOIN public.site w ON (w.operator_id, w.id) = (f.operator_id, f.site_id)
    LEFT JOIN public.observation o
      ON (o.operator_id, o.event_id) = (f.operator_id, f.return_event_id)
    WHERE f.station_id IS NOT NULL AND timezone(w.timezone,
        coalesce(o.occurred_at, clock_timestamp()))::date >= :first
""")


@dataclass(frozen=True)
class Capacity:
    """What one entity has at a site. `care` holds the days on which it treated."""

    site: UUID
    stations: frozenset[UUID]
    care: frozenset[date]
    faults: dict[date, Spans]
    # The day at the site when this was read, and how much of it had passed.
    day: date
    hours: Decimal = Decimal(0)


@dataclass
class Twice:
    station_days: int = 0
    station_hours: Decimal = field(default_factory=Decimal)
    fault_hours: Decimal = field(default_factory=Decimal)


def stations(conn: Connection) -> frozenset[UUID]:
    return frozenset(conn.scalars(_STATIONS))


def faults(conn: Connection, first: date) -> dict[date, Spans]:
    rows = conn.execute(_FAULTS, {"first": first}).all()
    if not rows:
        return {}
    spans = [(row.station_id, row.opened_at, row.until) for row in rows]
    return by_day(spans, first, ZoneInfo(rows[0].timezone))


def by_day(
    spans: Iterable[tuple[UUID, datetime, datetime]], first: date, zone: tzinfo
) -> dict[date, Spans]:
    """Cut each time without a station at midnight of the site, from `first` on."""
    days: defaultdict[date, Spans] = defaultdict(dict)
    for station, start, end in spans:
        day = max(first, start.astimezone(zone).date())
        while (dawn := _midnight(day, zone)) < end:
            day += timedelta(days=1)
            a, b = max(start, dawn), min(end, _midnight(day, zone))
            if a < b:
                days[day - timedelta(days=1)].setdefault(station, []).append((a, b))
    return dict(days)


def _midnight(day: date, zone: tzinfo) -> datetime:
    # In UTC, so that a day on which the clock changes has its real length.
    return datetime.combine(day, time(), zone).astimezone(UTC)


def hours(day: Spans) -> Decimal:
    """Two faults of one station at the same moment are one time without it."""
    seconds = 0.0
    for spans in day.values():
        reached = None
        for start, end in sorted(spans):
            begin = start if reached is None else max(start, reached)
            if end > begin:
                seconds += (end - begin).total_seconds()
                reached = end
    return Decimal(seconds) / 3600


def counted_twice(places: Iterable[Capacity]) -> dict[date, Twice]:
    sites: defaultdict[UUID, list[Capacity]] = defaultdict(list)
    for place in places:
        sites[place.site].append(place)
    found: defaultdict[date, Twice] = defaultdict(Twice)
    for same in sites.values():
        if sum(len(one.stations) for one in same) == len(_all(same)):
            continue
        for day in _days_until(same):
            open_ = [
                one for one in same if one.care and min(one.care) <= day <= one.day
            ]
            length = {
                # Another site can have the next day already.
                id(one): Decimal(24) if day < one.day else one.hours
                for one in open_
            }
            # Each entity was read at its own moment, so a shared one has the later one.
            once: dict[UUID, Decimal] = {}
            for one in open_:
                for station in one.stations:
                    known = once.get(station, Decimal(0))
                    once[station] = max(known, length[id(one)])
            found[day].station_hours += sum(
                (len(one.stations) * length[id(one)] for one in open_), Decimal(0)
            ) - sum(once.values(), Decimal(0))
            busy = [one for one in same if day in one.care]
            found[day].station_days += sum(len(one.stations) for one in busy) - len(
                _all(busy)
            )
        for day in {day for one in same for day in one.faults}:
            each = [one.faults.get(day, {}) for one in same]
            together: Spans = defaultdict(list)
            for spans in each:
                for station, some in spans.items():
                    together[station] += some
            found[day].fault_hours += sum(map(hours, each), Decimal(0)) - hours(
                together
            )
    return {day: one for day, one in sorted(found.items()) if one != Twice()}


def _all(places: Iterable[Capacity]) -> frozenset[UUID]:
    return frozenset().union(*(one.stations for one in places))


def _days_until(places: list[Capacity]) -> Iterator[date]:
    day = min((min(one.care) for one in places if one.care), default=None)
    last = max(one.day for one in places)
    while day is not None and day <= last:
        yield day
        day += timedelta(days=1)
