from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.stock.issue.contracts import UseRequest

LINE, LOT, RECIPE, ITEM = (str(UUID(int=i)) for i in range(1, 5))


def body(**changes: Any) -> dict[str, Any]:
    return {
        "occurred_at": "2026-01-05T05:00:00Z",
        "serial": " syn-dz-1 ",
        "serial_version": 0,
        "capture": "barcode",
        "kit": {
            "recipe_id": RECIPE,
            "components": [{"line_id": LINE, "lot_id": LOT, "quantity": "0.5"}],
        },
        **changes,
    }


def kit(**changes: Any) -> dict[str, Any]:
    component = {"line_id": LINE, "lot_id": LOT, "quantity": "1", **changes}
    return {"kit": {"recipe_id": RECIPE, "components": [component]}}


def test_scanned_serial_is_normalised_like_the_catalogue() -> None:
    assert UseRequest.model_validate(body()).serial == "SYN-DZ-1"


@pytest.mark.parametrize(
    "changes",
    [
        {"occurred_at": "2026-01-05T05:00:00"},
        {"serial": "a b"},
        {"serial": ""},
        {"serial_version": -1},
        {"capture": "guess"},
        {"capture": "manual"},
        {"capture_reason": "damaged_label"},
        {"byo_check": {"serial_matches": True, "model_matches": True}},
        {
            "byo_check": {
                "serial_matches": True,
                "model_matches": False,
                "not_expired": True,
            }
        },
        {"kit": {"recipe_id": RECIPE, "components": []}},
        kit(quantity="0"),
        kit(quantity="0.0000001"),
        kit(quantity=1),
        kit(substituted_for=ITEM),
        kit(substitution_reason="out_of_stock"),
        kit(substituted_for=ITEM, substitution_reason="Asked by Mr X"),
        {"patient_ref": "P1"},
    ],
)
def test_incomplete_or_ambiguous_requests_are_rejected(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        UseRequest.model_validate(body(**changes))


def test_manual_capture_and_substitution_need_their_reasons() -> None:
    accepted = UseRequest.model_validate(
        body(
            capture="manual",
            capture_reason="damaged_label",
            **kit(substituted_for=ITEM, substitution_reason="out_of_stock"),
        )
    )
    assert accepted.capture_reason == "damaged_label"
    assert accepted.kit.components[0].substitution_reason == "out_of_stock"


def test_repeated_component_lines_are_rejected() -> None:
    repeated = body()
    repeated["kit"]["components"] *= 2
    with pytest.raises(ValidationError):
        UseRequest.model_validate(repeated)
