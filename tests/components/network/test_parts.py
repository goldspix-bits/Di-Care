"""What one centre gives can be stored and read back without any change."""

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

import pytest

from app.network import care, parts, rules, supply
from app.network.capacity import Capacity


def test_every_tally_comes_back_as_it_was() -> None:
    money = rules.Tally(booked=3, fault_hours=Decimal("1.25"))
    money.money["INR", "late_minor"] = 125000
    money.used["power", "kWh"] = Decimal("0.1")
    treated = care.Tally(delivered=2, patients=2, minutes=Decimal(481) / 3)
    treated.causes["missed", "travel"] = 4
    for one in (money, treated, supply.Tally(short_days=2)):
        stored = json.loads(json.dumps(parts.pack(one)))
        assert parts.unpack(type(one), stored) == one


def test_the_stations_of_a_centre_come_back_as_they_were() -> None:
    station, day = UUID(int=7), date(2026, 12, 14)
    span = (
        datetime(2026, 12, 14, 3, tzinfo=UTC),
        datetime(2026, 12, 14, 5, tzinfo=UTC),
    )
    one = Capacity(
        UUID(int=1),
        frozenset({station}),
        frozenset({day}),
        {day: {station: [span]}},
        day,
    )
    assert parts.unpack(Capacity, json.loads(json.dumps(parts.pack(one)))) == one


def test_a_reference_to_a_patient_is_never_stored() -> None:
    with pytest.raises(ValueError, match="patient"):
        parts.pack(care.Tally(people={UUID(int=5)}))
