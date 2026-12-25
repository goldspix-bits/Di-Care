"""The rules for totals of a month, without a database."""

from datetime import date

import pytest
from pydantic import ValidationError

from app.identity.access import FixedRoles
from app.monthly.contracts import MonthTotals
from app.monthly.service import FIELDS, full_months


def test_only_full_months_can_be_typed() -> None:
    assert full_months(date(2027, 1, 1))[:2] == (date(2026, 12, 1), date(2026, 11, 1))
    assert full_months(date(2026, 12, 31))[0] == date(2026, 11, 1)


@pytest.mark.parametrize(
    "typed",
    [
        {},
        {"staff": 9},
        {"staff": 9, "staff_trained": 10},
        {"catheter_patients": 3},
        {"patients": 2, "catheter_patients": 3},
        {"infections": 1},
        {"deaths": -1},
        {"deaths": "1"},
        {"complaints": 1, "complaints_closed": 1, "note": "a name"},
    ],
)
def test_totals_that_do_not_fit_are_refused(typed: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        MonthTotals.model_validate(typed)


def test_what_nobody_counted_stays_unknown() -> None:
    totals = MonthTotals(patients=20, staff=4, staff_trained=0)
    assert totals.catheter_patients is None and totals.deaths is None
    assert totals.staff_trained == 0


def test_every_total_is_a_number_and_only_managers_type() -> None:
    schema = MonthTotals.model_json_schema()["properties"]
    assert set(schema) == set(FIELDS)
    for one in schema.values():
        assert {part["type"] for part in one["anyOf"]} == {"integer", "null"}
    roles = FixedRoles()
    assert roles.permits("manager", "monthly.record")
    for role in ("capture", "technician", "billing", "headoffice", "admin", "auditor"):
        assert not roles.permits(role, "monthly.record")
        assert not roles.permits(role, "monthly.read")
