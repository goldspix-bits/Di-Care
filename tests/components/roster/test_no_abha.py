"""Care never waits for a national health account."""

import json
from pathlib import Path
from typing import Any

NAMES = ("abha", "abdm", "health_id", "national_id", "aadhaar")
ROOT = Path(__file__).parents[3]


def _names(part: Any) -> set[str]:
    """Every field and parameter of the contract."""
    if isinstance(part, list):
        return set().union(*(_names(one) for one in part))
    if not isinstance(part, dict):
        return set()
    here = (
        set(part["properties"]) if isinstance(part.get("properties"), dict) else set()
    )
    if "in" in part and isinstance(part.get("name"), str):
        here.add(part["name"])
    return here.union(*(_names(one) for one in part.values()))


def test_no_request_or_answer_asks_for_an_abha_number() -> None:
    contract = json.loads((ROOT / "contracts/openapi.json").read_text(encoding="utf-8"))
    names = {name.lower() for name in _names(contract)}
    # The fields of a start are among them, so this looks at the real contract.
    assert {"patient_confirmed", "station_id", "source_booking_id"} <= names
    assert not {name for name in names if any(word in name for word in NAMES)}
