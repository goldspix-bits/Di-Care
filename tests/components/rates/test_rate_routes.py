from datetime import UTC, date, datetime
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.finance.contracts.pricing import ServiceDisposition
from app.finance.rates.contracts import RateBoard, RateChange, RateResult
from app.finance.rates.routes import rate_router
from app.finance.rates.service import Changed
from app.identity.access import PRIVILEGED, Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.contracts import CommandReceipt
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused

KEY, RATE = UUID(int=50), UUID(int=60)
NOW = datetime(2026, 12, 1, 8, tzinfo=UTC)
AT = "2026-12-01T08:00:00Z"
BINDING = Binding(
    subject="synthetic",
    role="billing",
    scope=Scope(*(UUID(int=i) for i in range(1, 6))),
)
PRICE: dict[str, Any] = {
    "requested_at": AT, "amount_minor": 300000, "source_ref": "contract/26",
    "effective_from": "2026-12-01",
}  # fmt: skip
NEW = {
    **PRICE, "setting": "centre", "payer": "PAYER", "contract": "C26", "package": "HD",
    "service": "HD-FIRST", "disposition": "FIRST", "currency": "INR",
}  # fmt: skip
CHANGE = RateChange(
    change_id=KEY, kind="add", replaces_id=None, present_amount_minor=None,
    amount_minor=300000, currency="INR", effective_from=date(2026, 12, 1),
    effective_until=None, source_ref="contract/26", inclusions=(), extras=(),
    state="open", requested_by=UUID(int=2), requested_at=NOW, decision=None,
    setting="centre", payer="PAYER", contract="C26", package="HD", service="HD-FIRST",
    disposition=ServiceDisposition.FIRST,
)  # fmt: skip
SERVICE = "app.finance.rates.service."
COMMANDS: list[tuple[str, str, dict[str, Any]]] = [
    ("", "request_rate", NEW),
    (f"/{RATE}/price", "request_change", PRICE),
    (
        f"/{RATE}/end",
        "request_change",
        {"requested_at": AT, "source_ref": "letter/7", "effective_from": "2026-12-31"},
    ),
    (
        f"/{RATE}/decision",
        "decide_rate",
        {
            "decided_at": AT,
            "verdict": "approve",
            "reason": "checked",
            "proof_id": str(KEY),
        },
    ),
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
    app.include_router(rate_router(access, reader, writer))
    return TestClient(app)


@pytest.mark.parametrize(("path", "name", "body"), COMMANDS)
def test_each_change_needs_a_key(path: str, name: str, body: dict[str, Any]) -> None:
    calls: list[str] = []
    result = RateResult(
        receipt=CommandReceipt(event_id=KEY, accepted_at=NOW), change=CHANGE
    )
    for created, status in ((True, 201), (False, 200)):
        with patch(SERVICE + name, return_value=Changed(result, created)) as run:
            answer = client(calls).post(
                "/api/v1/rates" + path, json=body, headers={"Idempotency-Key": str(KEY)}
            )
        assert (answer.status_code, run.call_count) == (status, 1)
    assert calls == ["write"] * 4
    with patch(SERVICE + name) as run:
        assert client([]).post("/api/v1/rates" + path, json=body).status_code >= 400
    run.assert_not_called()


@pytest.mark.parametrize(
    "wrong",
    [
        {"amount_minor": -1},
        {"amount_minor": 1.5},
        {"currency": "rupee"},
        {"effective_until": "2026-12-01"},
        {"source_ref": ""},
        {"unknown": 1},
    ],
)
def test_a_wrong_rate_is_refused(wrong: dict[str, Any]) -> None:
    with patch(SERVICE + "request_rate") as run:
        answer = client([]).post(
            "/api/v1/rates",
            json={**NEW, **wrong},
            headers={"Idempotency-Key": str(KEY)},
        )
    assert answer.status_code == 422
    run.assert_not_called()


def test_rates_are_read_live() -> None:
    calls: list[str] = []
    board = RateBoard(today=date(2026, 12, 1), rates=(), changes=(CHANGE,), unpriced=())
    with patch(SERVICE + "read_rates", return_value=board):
        answer = client(calls).get("/api/v1/rates")
    assert answer.json()["changes"][0]["amount_minor"] == 300000
    assert answer.headers["cache-control"] == "no-store"
    assert calls == ["read"] * 2


def test_who_asks_never_decides() -> None:
    roles = FixedRoles()
    for role in ("billing", "approver", "manager", "capture"):
        may = {
            a
            for a in ("finance.rate.request", "finance.rate.decide")
            if roles.permits(role, a)
        }
        assert may == {
            "billing": {"finance.rate.request"},
            "approver": {"finance.rate.decide"},
        }.get(role, set())
    assert "finance.rate.decide" in PRIVILEGED
