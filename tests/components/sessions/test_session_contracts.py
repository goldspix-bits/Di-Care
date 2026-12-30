import json
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.patients.keys import PatientKeys
from app.sessions.contracts import (
    FinishRequest,
    OpenedSupply,
    StartRequest,
    UndeliveredRequest,
)
from app.sessions.lifecycle import Refused
from app.sessions.service import _decode_cursor, _encode_cursor

AT = "2026-01-05T10:30:00Z"
LINE = {
    "line_id": str(UUID(int=1)),
    "item_id": str(UUID(int=2)),
    "lot_id": str(UUID(int=3)),
    "quantity": "0.5",
}
START = {
    "occurred_at": AT,
    "station_id": str(UUID(int=4)),
    "loop_id": str(UUID(int=5)),
    "loop_version": 1,
    "patient_confirmed": True,
}


@pytest.mark.parametrize(
    "change",
    [
        {"patient_confirmed": False},
        {"loop_version": 0},
        {"occurred_at": "2026-01-05T10:30:00"},
        {"readiness": "released"},
        {"operator_id": str(UUID(int=6))},
    ],
)
def test_start_cannot_assert_release_scope_or_unconfirmed_patient(
    change: dict[str, Any],
) -> None:
    StartRequest.model_validate(START)
    with pytest.raises(ValidationError):
        StartRequest.model_validate({**START, **change})


def test_reasons_are_required_codes() -> None:
    FinishRequest.model_validate({"occurred_at": AT, "outcome": "completed"})
    FinishRequest.model_validate(
        {"occurred_at": AT, "outcome": "shortened", "reason": "power_failure"}
    )
    for body in (
        {"outcome": "shortened"},
        {"outcome": "completed", "reason": "Free text naming a person"},
        {"outcome": "missed", "reason": "no_show"},
    ):
        with pytest.raises(ValidationError):
            FinishRequest.model_validate({"occurred_at": AT, **body})
    with pytest.raises(ValidationError):
        UndeliveredRequest.model_validate({"occurred_at": AT, "outcome": "missed"})


@pytest.mark.parametrize(
    "quantity", ["0", "0.000000", "-1", "NaN", "1e3", "0.0000001", "1" * 15, 1]
)
def test_opened_quantity_is_exact_and_positive(quantity: object) -> None:
    OpenedSupply.model_validate(LINE)
    with pytest.raises(ValidationError):
        OpenedSupply.model_validate({**LINE, "quantity": quantity})


def test_repeated_opened_line_is_refused() -> None:
    body = {"occurred_at": AT, "outcome": "cancelled", "reason": "patient_declined"}
    UndeliveredRequest.model_validate({**body, "opened": [LINE]})
    with pytest.raises(ValidationError):
        UndeliveredRequest.model_validate({**body, "opened": [LINE, LINE]})


def test_cursor_round_trip_and_rejection() -> None:
    assert _decode_cursor(_encode_cursor("A é", UUID(int=7))) == ("A é", UUID(int=7))
    for value in ("", "!", "bm90IGpzb24=", "WzEsMl0=", "W10=", "bnVsbA=="):
        with pytest.raises(Refused, match="invalid_cursor"):
            _decode_cursor(value)


def test_patient_identity_is_stable_and_separate_per_operator() -> None:
    first = PatientKeys(synthetic=True).patient_id(UUID(int=1), "SYN-1")
    assert first == PatientKeys(synthetic=True).patient_id(UUID(int=1), "SYN-1")
    assert first != PatientKeys(synthetic=True).patient_id(UUID(int=2), "SYN-1")
    assert first != PatientKeys(synthetic=True).patient_id(UUID(int=1), "SYN-2")


def test_published_contract_describes_every_session_route() -> None:
    document = json.loads(Path("contracts/openapi.json").read_text(encoding="utf-8"))
    assert document["x-contract-versions"]["sessions"] == "1.3.0"
    published = {
        (method, path)
        for path, item in document["paths"].items()
        for method, operation in item.items()
        if "sessions" in operation.get("tags", [])
    }
    assert published == {
        ("post", "/api/v1/rosters/commit"),
        ("get", "/api/v1/rosters"),
        ("get", "/api/v1/sessions/{session_id}"),
        ("post", "/api/v1/sessions/{session_id}/start"),
        ("post", "/api/v1/sessions/{session_id}/finish"),
        ("post", "/api/v1/bookings/{booking_id}/outcome"),
        ("get", "/api/v1/stations"),
        ("get", "/api/v1/receipts/{key}"),
    }
    for method, path in published:
        responses = document["paths"][path][method]["responses"]
        assert {"401", "403", "404", "409", "422", "503"} <= responses.keys()
