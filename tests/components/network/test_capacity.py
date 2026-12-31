"""Two billing entities can treat at the same stations of one site."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from app.network.capacity import Capacity, by_day, counted_twice, hours

SITE, OTHER, S, T, U = (UUID(int=n) for n in range(1, 6))
DAY, NEXT = date(2026, 12, 21), date(2026, 12, 22)
NIGHT = datetime(2026, 12, 21, tzinfo=UTC)


def at(hour: float) -> datetime:
    return NIGHT + timedelta(hours=hour)


def place(
    site: UUID, stations: set[UUID], care: set[date], *faults: tuple[UUID, float, float]
) -> Capacity:
    spans = [(station, at(start), at(end)) for station, start, end in faults]
    # Six hours of the last day have passed.
    days = by_day(spans, DAY, UTC)
    return Capacity(site, frozenset(stations), frozenset(care), days, NEXT, Decimal(6))


def test_a_station_of_two_entities_is_one_station() -> None:
    first = place(SITE, {S, T}, {DAY, NEXT}, (S, 1, 5))
    second = place(SITE, {S, U}, {DAY}, (S, 3, 8), (U, 1, 2))
    elsewhere = place(OTHER, {S}, {DAY}, (S, 1, 5))
    twice = counted_twice([first, second, elsewhere])
    # On the first day both use it, on the next day only one of them does.
    assert twice[DAY].station_days == 1
    assert NEXT not in twice or twice[NEXT].station_days == 0
    # Both began on the first day, and the second day has run for six hours.
    assert (twice[DAY].station_hours, twice[NEXT].station_hours) == (
        Decimal(24),
        Decimal(6),
    )
    # Out of use from one to eight, and not for nine hours.
    assert twice[DAY].fault_hours == 2


def test_nothing_is_taken_away_from_a_place_of_one_entity() -> None:
    places = [place(SITE, {S, T}, {DAY}, (S, 1, 5)), place(OTHER, {S}, {DAY})]
    assert counted_twice(places) == {}


def test_a_station_counts_from_the_first_care_of_either_entity() -> None:
    early = place(SITE, {S}, {DAY})
    late = place(SITE, {S}, {NEXT})
    twice = counted_twice([early, late])
    assert [(day, one.station_hours) for day, one in twice.items()] == [
        (NEXT, Decimal(6))
    ]


def test_a_shared_station_has_the_hours_of_the_later_look_and_no_other_has() -> None:
    early = Capacity(SITE, frozenset({S, T}), frozenset({DAY}), {}, DAY, Decimal(6))
    late = Capacity(SITE, frozenset({S, U}), frozenset({DAY}), {}, DAY, Decimal(10))
    # Six for T, ten for S and for U: 26 of 32.
    assert counted_twice([early, late])[DAY].station_hours == 6


def test_a_site_where_it_is_still_yesterday_has_only_the_hours_that_passed() -> None:
    # Elsewhere it is the next day already. Here both looked at eight in the evening.
    west = [
        Capacity(SITE, frozenset({S}), frozenset({DAY}), {}, DAY, Decimal(20))
        for _ in range(2)
    ]
    twice = counted_twice([*west, place(OTHER, {T}, {NEXT})])
    assert {day: one.station_hours for day, one in twice.items()} == {DAY: Decimal(20)}


def test_two_faults_of_one_station_at_once_are_one_time_without_it() -> None:
    spans = [(S, at(1), at(5)), (S, at(2), at(3)), (S, at(6), at(7)), (T, at(1), at(2))]
    assert hours(by_day(spans, DAY, UTC)[DAY]) == 6


def test_a_fault_over_midnight_belongs_to_both_days_of_the_site() -> None:
    zone = ZoneInfo("Asia/Kolkata")
    # Half past eleven in the evening until two in the morning.
    days = by_day([(S, at(18), at(20.5))], DAY, zone)
    assert {day: hours(one) for day, one in days.items()} == {
        DAY: Decimal("0.5"),
        NEXT: Decimal(2),
    }
    # What came before the first day of the view is left out.
    assert set(by_day([(S, at(18), at(20.5))], NEXT, zone)) == {NEXT}
    assert by_day([(S, at(5), at(5))], DAY, zone) == {}
