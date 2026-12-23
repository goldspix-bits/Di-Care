from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.stock.counts.rules import Prior, Variance, VariancePolicy, assess

DAY = date(2026, 3, 30)
POLICY = VariancePolicy(value_threshold_minor=200_000, currency="INR")
CHEAP = Variance(Decimal(0), Decimal(0), 1, None, DAY)


def reasons(
    observed: str,
    expected: str,
    cost: int | None = 1,
    *prior: Prior,
    cause: str | None = None,
    policy: VariancePolicy | None = POLICY,
) -> list[str]:
    line = Variance(Decimal(expected), Decimal(observed), cost, cause, DAY)
    return list(assess(line, prior, policy))


@pytest.mark.parametrize(
    ("observed", "expected", "found"),
    [
        ("100", "100", []),
        ("105", "100", []),
        ("95", "100", []),
        ("106", "100", ["quantity"]),
        ("94", "100", ["quantity"]),
        ("105.000001", "100", ["quantity"]),
        ("128", "140", ["quantity"]),
        # The ledger may be below zero when a receipt was never entered.
        ("0", "-6", ["quantity"]),
    ],
)
def test_quantity_boundary_uses_low_cost_units(
    observed: str, expected: str, found: list[str]
) -> None:
    assert reasons(observed, expected) == found


def test_delta_is_observed_minus_expected() -> None:
    assert replace(CHEAP, observed=Decimal(128), expected=Decimal(140)).delta == -12


@pytest.mark.parametrize(
    ("units", "cost", "found"),
    [
        ("4", 60_000, ["value"]),
        ("4", 50_000, ["value"]),
        ("4", 49_999, []),
        ("0.5", 400_000, ["value"]),
        ("0.5", 399_999, []),
        ("5", 0, []),
    ],
)
def test_value_boundary_includes_the_exact_threshold(
    units: str, cost: int, found: list[str]
) -> None:
    assert reasons(units, "0", cost) == found
    assert reasons("0", units, cost) == found


def test_zero_threshold_still_needs_exposure() -> None:
    policy = VariancePolicy(value_threshold_minor=0, currency="INR")
    assert reasons("1", "0", 0, policy=policy) == []
    assert reasons("1", "0", 1, policy=policy) == ["value"]


def test_unknown_cost_or_threshold_is_reviewed_and_never_assumed_small() -> None:
    assert reasons("1", "0", None) == ["missing_cost"]
    assert reasons("1", "0", 1, policy=None) == ["missing_threshold"]
    assert reasons("7", "0", None, policy=None) == [
        "quantity",
        "missing_cost",
        "missing_threshold",
    ]
    assert reasons("1", "1", None, policy=None) == []


@pytest.mark.parametrize(
    ("day", "found"),
    [
        (date(2026, 3, 2), ["repeat_cause"]),  # 28 days earlier
        (date(2026, 3, 1), []),  # 29 days earlier
        (DAY, ["repeat_cause"]),
        (date(2026, 3, 31), []),  # A later count is not history.
    ],
)
def test_recurrence_window_includes_day_28(day: date, found: list[str]) -> None:
    prior = Prior(day, "miscount")
    assert reasons("1", "0", 1, prior, cause="miscount") == found


def test_repeat_needs_the_same_cause_or_is_tracked_as_unexplained() -> None:
    known, unknown = Prior(DAY, "miscount"), Prior(DAY, None)
    assert reasons("1", "0", 1, known, cause="breakage") == []
    assert reasons("1", "0", 1, known) == ["unexplained_repeat"]
    assert reasons("1", "0", 1, unknown, cause="miscount") == ["unexplained_repeat"]
    assert reasons("1", "0", 1, known, unknown, cause="miscount") == [
        "repeat_cause",
        "unexplained_repeat",
    ]
    assert reasons("1", "1", 1, known, cause="miscount") == []


def test_simultaneous_triggers_are_all_kept_in_one_order() -> None:
    assert reasons("128", "140", 60_000, Prior(DAY, "miscount"), cause="miscount") == [
        "quantity",
        "value",
        "repeat_cause",
    ]


def test_policy_rejects_values_it_cannot_apply() -> None:
    for wrong in (
        {"value_threshold_minor": -1, "currency": "INR"},
        {"value_threshold_minor": 1, "currency": "inr"},
        {"value_threshold_minor": 1.5, "currency": "INR"},
        {"value_threshold_minor": 1, "currency": "INR", "review_days": 0},
    ):
        with pytest.raises(ValidationError):
            VariancePolicy.model_validate(wrong)
