from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest

from app.finance.contracts.pricing import ServiceDisposition
from app.sessions.lifecycle import Refused
from app.stock.issue.eligibility import Component, Lot, Unit, check_kit, check_unit


def uid(number: int) -> UUID:
    return UUID(int=number)


DAY = date(2026, 1, 5)
PATIENT, STRANGER = uid(1), uid(2)
TUBING, SALINE, OTHER = uid(11), uid(12), uid(13)

UNUSED = Unit(
    owner="OPERATOR",
    state="AVAILABLE",
    version=0,
    max_uses=3,
    uses=0,
    patient=None,
    expiry=date(2026, 1, 5),
    in_use=False,
)
USED = replace(UNUSED, version=1, uses=1, patient=PATIENT)
BYO = replace(UNUSED, owner="BYO", patient=PATIENT, expiry=None)


def check(unit: Unit, **changes: Any) -> ServiceDisposition:
    given: dict[str, Any] = dict(
        patient=PATIENT, version=unit.version, day=DAY, byo_checked=unit.owner == "BYO"
    )
    return check_unit(unit, **{**given, **changes})


def refusal(call: Any) -> tuple[int, str, tuple[str, ...]]:
    with pytest.raises(Refused) as caught:
        call()
    return caught.value.status, caught.value.code, caught.value.fields


@pytest.mark.parametrize(
    ("unit", "expected"),
    [
        (UNUSED, ServiceDisposition.FIRST),
        (USED, ServiceDisposition.REPEAT),
        (replace(USED, uses=2, version=2), ServiceDisposition.REPEAT),
        (BYO, ServiceDisposition.BYO),
        # A patient's own dialyzer stays theirs on every later use.
        (replace(BYO, uses=1, version=1), ServiceDisposition.BYO),
    ],
)
def test_ownership_follows_owner_and_accepted_uses(
    unit: Unit, expected: ServiceDisposition
) -> None:
    assert check(unit) is expected


@pytest.mark.parametrize(
    ("unit", "changes", "code"),
    [
        (USED, {"version": 0}, "serial_changed"),
        (replace(UNUSED, state="DISCARDED"), {}, "serial_unavailable"),
        (replace(UNUSED, state="HELD"), {}, "serial_unavailable"),
        (replace(USED, uses=3, state="EXHAUSTED"), {}, "uses_exhausted"),
        (replace(USED, uses=3), {}, "uses_exhausted"),
        (USED, {"patient": STRANGER}, "wrong_patient"),
        (BYO, {"patient": STRANGER}, "wrong_patient"),
        (replace(USED, in_use=True), {}, "serial_in_use"),
        (UNUSED, {"day": date(2026, 1, 6)}, "lot_expired"),
        (replace(UNUSED, expiry=None), {}, "lot_expiry_unknown"),
    ],
)
def test_ineligible_serials_are_blocked(
    unit: Unit, changes: dict[str, Any], code: str
) -> None:
    assert refusal(lambda: check(unit, **changes)) == (409, code, ("serial",))


def test_wrong_patient_is_reported_before_a_stale_version() -> None:
    # Refreshing cannot make another patient's dialyzer acceptable.
    assert refusal(lambda: check(USED, patient=STRANGER, version=0))[1] == (
        "wrong_patient"
    )


def test_byo_needs_the_explicit_check_and_operator_stock_must_not_claim_it() -> None:
    assert refusal(lambda: check(BYO, byo_checked=False)) == (
        422,
        "byo_check_required",
        ("byo_check",),
    )
    assert refusal(lambda: check(UNUSED, byo_checked=True)) == (
        422,
        "byo_check_not_applicable",
        ("byo_check",),
    )


LOTS = {
    uid(21): Lot(TUBING, DAY, labelled=False),
    uid(22): Lot(SALINE, None, labelled=False),
    uid(23): Lot(OTHER, date(2027, 1, 1), labelled=False),
    uid(24): Lot(TUBING, date(2026, 1, 4), labelled=False),
    uid(25): Lot(OTHER, date(2027, 1, 1), labelled=True),
}
RECIPE = frozenset({TUBING, SALINE})


def line(lot: int, planned: UUID | None = None, reason: str | None = None) -> Component:
    return Component(uid(100 + lot), uid(lot), Decimal("1"), planned, reason)


def test_planned_lots_and_explained_substitutes_are_accepted() -> None:
    check_kit((line(21), line(22)), LOTS, RECIPE, DAY)
    check_kit((line(21), line(23, SALINE, "out_of_stock")), LOTS, RECIPE, DAY)


@pytest.mark.parametrize(
    ("bad", "status", "code"),
    [
        (line(99), 422, "unknown_lot"),
        (line(24), 409, "lot_expired"),
        (line(23), 422, "substitution_required"),
        # The replaced item must be planned, and not the item itself.
        (line(23, OTHER, "out_of_stock"), 422, "invalid_substitution"),
        (line(21, TUBING, "out_of_stock"), 422, "invalid_substitution"),
        (line(23, uid(77), "out_of_stock"), 422, "invalid_substitution"),
        # A serialised dialyzer is counted by its scan, never as a component.
        (line(25, SALINE, "out_of_stock"), 422, "serial_required"),
    ],
)
def test_wrong_component_names_its_line(bad: Component, status: int, code: str) -> None:
    assert refusal(lambda: check_kit((line(21), bad), LOTS, RECIPE, DAY)) == (
        status,
        code,
        ("kit.components.1",),
    )
