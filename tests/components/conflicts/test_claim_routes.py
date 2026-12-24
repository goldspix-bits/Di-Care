from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.contracts import CommandReceipt, SessionView
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused
from app.stock.conflicts.contracts import ClaimResult, DisputeList
from app.stock.conflicts.routes import conflict_router
from app.stock.conflicts.service import CONTESTED, Claimed

KEY, SESSION, OTHER = (UUID(int=i) for i in (50, 60, 70))
NOW = datetime(2026, 3, 30, 12, tzinfo=UTC)
BINDING = Binding(
    subject="synthetic",
    role="capture",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
BODY: dict[str, Any] = {
    "occurred_at": "2026-03-30T12:00:00Z",
    "serial": "SYN-1",
    "serial_version": 0,
    "capture": "barcode",
    "kit": {
        "recipe_id": str(OTHER),
        "components": [
            {"line_id": str(KEY), "lot_id": str(OTHER), "quantity": "1"},
        ],
    },
}
PATH = f"/api/v1/sessions/{SESSION}/claims"
SESSION_VIEW = SessionView.model_validate(
    {
        "session_id": SESSION, "booking_id": OTHER, "source_booking_id": "B1",
        "service_date": "2026-03-30", "shift_code": "AM", "patient_ref": "PA",
        "patient_id": OTHER, "booked_service": "HD", "payer_code": "PAYER",
        "state": "started", "version": 2, "station_id": OTHER, "loop_version": 1,
        "started_at": NOW, "ended_at": None, "reason": None, "opened": (),
        "disposition": None,
    }
)  # fmt: skip
SERVICE = "app.stock.conflicts.routes.service."


def client(calls: list[str]) -> TestClient:
    def reader(request: Request) -> tuple[str, Binding]:
        calls.append("read")
        return "synthetic", BINDING

    def writer(request: Request) -> tuple[str, Binding]:
        calls.append("write")
        return "synthetic", BINDING

    app = FastAPI()
    app.add_exception_handler(Refused, refused)
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    app.include_router(conflict_router(access, reader, writer))
    return TestClient(app)


def test_a_contested_claim_is_saved_and_not_an_error() -> None:
    result = ClaimResult(
        receipt=CommandReceipt(event_id=KEY, accepted_at=NOW),
        decision="contested",
        reason="serial_changed",
        dispute_id=OTHER,
        use=None,
        session=SESSION_VIEW,
    )
    calls: list[str] = []
    for created, status in ((True, 201), (False, 200)):
        with patch(
            SERVICE + "submit_claim", return_value=Claimed(result, created)
        ) as run:
            answer = client(calls).post(
                PATH, json=BODY, headers={"Idempotency-Key": str(KEY)}
            )
        assert answer.status_code == status, answer.text
        shown = answer.json()
        assert (shown["decision"], shown["dispute_id"]) == ("contested", str(OTHER))
        assert run.call_args.args[1:5] == ("synthetic", BINDING, KEY, SESSION)
    assert calls == ["write"] * 4


@pytest.mark.parametrize(
    ("change", "headers"),
    [
        ({"serial_version": -1}, {"Idempotency-Key": str(KEY)}),
        ({"decision": "accepted"}, {"Idempotency-Key": str(KEY)}),
        ({"occurred_at": "2026-03-30T12:00:00"}, {"Idempotency-Key": str(KEY)}),
        ({}, {}),
    ],
)
def test_a_claim_needs_a_key_and_a_complete_report(
    change: dict[str, Any], headers: dict[str, str]
) -> None:
    with patch(SERVICE + "submit_claim") as run:
        answer = client([]).post(PATH, json={**BODY, **change}, headers=headers)
    assert 400 <= answer.status_code < 500
    run.assert_not_called()


def test_disputes_are_listed() -> None:
    calls: list[str] = []
    with patch(SERVICE + "read_disputes", return_value=DisputeList(disputes=())):
        answer = client(calls).get("/api/v1/disputes")
    assert (answer.status_code, answer.json()) == (200, {"disputes": []})
    assert calls == ["read"] * 2


def test_only_competing_records_are_contested() -> None:
    # These describe the report itself. Keeping them would hold a unit for nothing.
    for code in (
        "unknown_serial", "unknown_lot", "time_in_future", "not_found",
        "session_not_started", "after_session_end", "lot_expired",
    ):  # fmt: skip
        assert code not in CONTESTED
