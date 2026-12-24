"""Rebuild balances from the movements alone, and find what nobody accepted."""

import importlib.util
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

spec = importlib.util.spec_from_file_location(
    "races", Path(__file__).with_name("verify_http.py")
)
assert spec and spec.loader
races: Any = importlib.util.module_from_spec(spec)
spec.loader.exec_module(races)

RECEIPT = ("lot", "receipt", "140", None, True)
USE = ("lot", "issue", "-1", "u1", True)
FIX = ("lot", "adjustment", "-12", "d1", True)


def test_a_balance_is_the_sum_of_its_accepted_movements() -> None:
    assert races.rebuild([RECEIPT, USE, FIX]) == {"lot": Decimal(127)}


@pytest.mark.parametrize(
    "rows",
    [
        # A movement without an accepted source.
        [RECEIPT, ("lot", "issue", "-1", "u1", False)],
        # The same event moved the same lot twice.
        [RECEIPT, USE, USE],
        [RECEIPT, FIX, FIX],
        # Stock that never came in.
        [USE],
    ],
)
def test_a_gap_in_the_trace_is_found(rows: list[tuple[Any, ...]]) -> None:
    with pytest.raises(AssertionError):
        races.rebuild(rows)
