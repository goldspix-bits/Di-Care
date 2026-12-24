from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.identity.access import _ROLES, PRIVILEGED, Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.contracts import CommandReceipt
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused
from app.stock.issue.contracts import SerialView
from app.stock.reuse.contracts import DialyzerCheck, DialyzerResult
from app.stock.reuse.routes import reuse_router

KEY, POLICY, PROOF = (str(UUID(int=i)) for i in (50, 60, 70))
AT = "2026-03-30T12:00:00Z"
BINDING = Binding(
    subject="synthetic",
    role="capture",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
ASK = {
    "requested_at": AT, "item_id": POLICY, "max_uses": 3, "evidence_ref": "IFU-7",
    "reason": "maker_permits",
}  # fmt: skip
DECIDE = {"decided_at": AT, "verdict": "approve", "reason": "seen", "proof_id": PROOF}
END = {"ended_at": AT, "reason": "recall"}
TEST = {
    "tested_at": AT, "volume_pct": 92, "leak_passed": True, "disinfectant_clear": True,
    "label_readable": True, "evidence_ref": "FORM-1",
}  # fmt: skip
DISCARD = {"discarded_at": AT, "reason": "suspect"}
UNIT = SerialView(
    serial_id=UUID(int=9), serial="DZ-1", owner="OPERATOR", state="DISCARDED", version=1,
    uses=0, max_uses=1, in_use=False, patient_id=None, item_code="DZ", lot_code="L",
    expiry=None,
)  # fmt: skip
RESULT = DialyzerResult(
    receipt=CommandReceipt(
        event_id=UUID(KEY), accepted_at=datetime(2026, 3, 30, tzinfo=UTC)
    ),
    serial=UNIT,
)
SERVICE = "app.stock.reuse.routes.service."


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
    app.include_router(reuse_router(access, reader, writer))
    return TestClient(app)


@pytest.mark.parametrize(
    ("name", "path", "body"),
    [
        ("record_test", "serials/dz-1/release-tests", TEST),
        ("discard", "serials/dz-1/discard", DISCARD),
    ],
)
def test_commands_use_the_key_and_check_the_login_twice(
    name: str, path: str, body: dict[str, Any]
) -> None:
    calls: list[str] = []
    for created, status in ((True, 201), (False, 200)):
        with patch(SERVICE + name, return_value=(RESULT, created)) as run:
            answer = client(calls).post(
                f"/api/v1/{path}", json=body, headers={"Idempotency-Key": KEY}
            )
        assert answer.status_code == status
        # Labels are stored in capitals.
        assert run.call_args.args[1:5] == ("synthetic", BINDING, UUID(KEY), "DZ-1")
    assert calls == ["write"] * 4
    with patch(SERVICE + name) as run:
        assert client([]).post(f"/api/v1/{path}", json=body).status_code >= 400
    run.assert_not_called()


@pytest.mark.parametrize(
    ("path", "body", "change"),
    [
        ("reuse-policies", ASK, {"max_uses": 1}),
        ("reuse-policies", ASK, {"min_volume_pct": 79}),
        ("reuse-policies", ASK, {"evidence_ref": "Dr Smith said so"}),
        (f"reuse-policies/{POLICY}/decision", DECIDE, {"verdict": "end"}),
        (f"reuse-policies/{POLICY}/decision", DECIDE, {"proof_id": None}),
        (f"reuse-policies/{POLICY}/end", END, {"reason": ""}),
        ("serials/DZ-1/release-tests", TEST, {"volume_pct": 101}),
        ("serials/DZ-1/release-tests", TEST, {"passed": True}),
    ],
)
def test_invalid_input_never_reaches_the_service(
    path: str, body: dict[str, Any], change: dict[str, Any]
) -> None:
    with (
        patch(SERVICE + "request_policy") as ask,
        patch(SERVICE + "decide_policy") as decide,
        patch(SERVICE + "record_test") as test,
    ):
        answer = client([]).post(
            f"/api/v1/{path}", json=body | change, headers={"Idempotency-Key": KEY}
        )
    assert answer.status_code >= 400
    for run in (ask, decide, test):
        run.assert_not_called()


def test_a_check_only_reads() -> None:
    calls: list[str] = []
    found = DialyzerCheck(
        serial=UNIT, problem="serial_unavailable", day=datetime(2026, 3, 30).date()
    )
    with patch(SERVICE + "check_dialyzer", return_value=found) as run:
        answer = client(calls).get(
            f"/api/v1/sessions/{POLICY}/dialyzer-check", params={"serial": "dz-1"}
        )
    assert answer.json()["problem"] == "serial_unavailable"
    assert run.call_args.args[3:] == (UUID(POLICY), "DZ-1")
    assert calls == ["read", "read"]


def test_who_decides_neither_asks_nor_tests() -> None:
    roles = FixedRoles()
    held = {
        action: {role for role in _ROLES if roles.permits(role, action)}
        for action in ("reuse.request", "reuse.decide", "reuse.test", "stock.discard")
    }
    assert held == {
        "reuse.request": {"manager"},
        "reuse.decide": {"medical"},
        "reuse.test": {"capture", "technician"},
        "stock.discard": {"capture", "technician", "stores"},
    }
    assert "reuse.decide" in PRIVILEGED
