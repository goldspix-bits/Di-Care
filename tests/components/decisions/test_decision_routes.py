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
from app.sessions.contracts import CommandReceipt
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused
from app.stock.decisions.contracts import (
    Adjustment,
    AdjustmentList,
    AdjustmentResult,
)
from app.stock.decisions.routes import decision_router
from app.stock.decisions.service import Changed

KEY, CASE, TARGET, PROOF = (UUID(int=i) for i in (50, 60, 70, 80))
NOW = datetime(2026, 3, 30, 12, tzinfo=UTC)
AT = "2026-03-30T12:00:00Z"
BINDING = Binding(
    subject="synthetic",
    role="capture",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
VIEW = Adjustment(
    adjustment_id=TARGET, case_id=CASE, revision=1, lot_id=KEY, delta="-12",
    cause="breakage", evidence_ref="form/12", reverses_id=None, state="open",
    requested_by=KEY, requested_at=NOW, decision=None, movement_id=None,
)  # fmt: skip
ASK = {"requested_at": AT, "cause": "breakage", "evidence_ref": "form/12"}
DECIDE = {
    "decided_at": AT,
    "verdict": "approve",
    "reason": "checked",
    "proof_id": str(PROOF),
}
SERVICE = "app.stock.decisions.routes.service."
HEADERS = {"Idempotency-Key": str(KEY)}
ROUTES: list[tuple[str, str, dict[str, Any], UUID]] = [
    (f"variance-cases/{CASE}/adjustments", "request_adjustment", ASK, CASE),
    (f"stock-adjustments/{TARGET}/reversals", "request_reversal", ASK, TARGET),
    (f"stock-adjustments/{TARGET}/decision", "decide_adjustment", DECIDE, TARGET),
]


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
    app.include_router(decision_router(access, reader, writer))
    return TestClient(app)


@pytest.mark.parametrize(("path", "name", "body", "target"), ROUTES)
def test_each_command_uses_its_key_and_checks_the_login_twice(
    path: str, name: str, body: dict[str, Any], target: UUID
) -> None:
    calls: list[str] = []
    receipt = CommandReceipt(event_id=KEY, accepted_at=NOW)
    for created, status in ((True, 201), (False, 200)):
        done = Changed(AdjustmentResult(receipt=receipt, adjustment=VIEW), created)
        with patch(SERVICE + name, return_value=done) as run:
            answer = client(calls).post("/api/v1/" + path, json=body, headers=HEADERS)
        assert (answer.status_code, answer.json()["adjustment"]["delta"]) == (
            status,
            "-12",
        )
        assert run.call_args.args[1:5] == ("synthetic", BINDING, KEY, target)
    assert calls == ["write"] * 4
    with patch(SERVICE + name) as run:
        assert client([]).post("/api/v1/" + path, json=body).status_code >= 400
    run.assert_not_called()


@pytest.mark.parametrize(
    ("route", "change"),
    [
        # Nobody chooses the quantity.
        (0, {"delta": "-1"}),
        (0, {"evidence_ref": "Mrs. Rao said so"}),
        (0, {"evidence_ref": ""}),
        (0, {"cause": "It broke"}),
        (2, {"verdict": "post"}),
        (2, {"proof_id": None}),
        (2, {"decided_at": "2026-03-30T12:00:00"}),
    ],
)
def test_an_unclear_command_is_refused(route: int, change: dict[str, Any]) -> None:
    path, name, body, _ = ROUTES[route]
    with patch(SERVICE + name) as run:
        answer = client([]).post(
            "/api/v1/" + path, json={**body, **change}, headers=HEADERS
        )
    assert answer.status_code == 422
    run.assert_not_called()


def test_requests_are_read_live() -> None:
    calls: list[str] = []
    found = AdjustmentList(adjustments=(VIEW,))
    with patch(SERVICE + "read_adjustments", return_value=found) as read:
        answer = client(calls).get(f"/api/v1/stock-adjustments?case_id={CASE}")
    assert (answer.status_code, len(answer.json()["adjustments"])) == (200, 1)
    assert answer.headers["cache-control"] == "no-store"
    assert read.call_args.args[3] == CASE
    assert calls == ["read"] * 2


def test_corrections_that_can_be_taken_back_have_their_own_list() -> None:
    calls: list[str] = []
    found = AdjustmentList(adjustments=(VIEW,))
    with patch(SERVICE + "read_adjustments", return_value=found) as read:
        answer = client(calls).get("/api/v1/stock-adjustments/reversible")
    assert (answer.status_code, len(answer.json()["adjustments"])) == (200, 1)
    assert answer.headers["cache-control"] == "no-store"
    assert read.call_args.kwargs == {"reversible": True}
    assert calls == ["read"] * 2


def test_nobody_both_asks_and_decides() -> None:
    roles = FixedRoles()
    ask, decide = "stock.adjustment.request", "stock.adjustment.decide"
    for role in ("capture", "billing", "release", "manager", "checker"):
        assert roles.permits(role, ask) == (role == "capture")
        assert roles.permits(role, decide) == (role == "checker")
    assert not roles.permits("checker", "stock.count")
