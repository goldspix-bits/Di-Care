from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.stock.counts.contracts import CountRequest

ITEM, LOT = str(UUID(int=1)), str(UUID(int=2))


def body(**line: Any) -> dict[str, Any]:
    return {
        "counted_at": "2026-03-30T12:00:00Z",
        "lines": [{"item_id": ITEM, "lot_id": LOT, "observed": "0", **line}],
    }


def test_an_empty_shelf_and_unknown_cost_are_valid_facts() -> None:
    line = CountRequest.model_validate(body()).lines[0]
    assert (line.observed, line.unit_cost, line.reported_cause) == ("0", None, None)


@pytest.mark.parametrize(
    "line",
    [
        {"observed": "-1"},
        {"observed": 1},
        {"observed": "1.0000001"},
        {"unit_cost": {"minor": -1, "currency": "INR"}},
        # A browser would have rounded it before it was sent.
        {"unit_cost": {"minor": 2**53, "currency": "INR"}},
        {"unit_cost": {"minor": "1", "currency": "INR"}},
        {"unit_cost": {"minor": 1.5, "currency": "INR"}},
        {"unit_cost": {"minor": 1}},
        {"reported_cause": "Dropped by Asha"},
        {"expected": "5"},
    ],
)
def test_ambiguous_lines_are_rejected(line: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        CountRequest.model_validate(body(**line))


def test_a_lot_is_counted_once_and_the_time_has_a_zone() -> None:
    twice = body()
    twice["lines"] *= 2
    with pytest.raises(ValidationError):
        CountRequest.model_validate(twice)
    with pytest.raises(ValidationError):
        CountRequest.model_validate({**body(), "counted_at": "2026-03-30T12:00:00"})
    with pytest.raises(ValidationError):
        CountRequest.model_validate({**body(), "lines": []})
