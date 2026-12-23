from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.finance.expenses.contracts import Expense, ExpenseList, ExpenseResult
from app.finance.expenses.policy import ExpensePolicy
from app.finance.expenses.routes import expense_router
from app.finance.expenses.service import Changed
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.contracts import CommandReceipt
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused

KEY, TARGET, PROOF = (UUID(int=i) for i in (50, 70, 80))
NOW = datetime(2026, 3, 30, 12, tzinfo=UTC)
AT = "2026-03-30T12:00:00Z"
BINDING = Binding(
    subject="synthetic",
    role="billing",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
VIEW = Expense(
    expense_id=TARGET, revision=1, source_ref="WO-1", category="maintenance",
    amount_minor=125_000, currency="INR", reason=None, evidence_ref="bill/7",
    reverses_id=None, state="open", requested_by=KEY, requested_at=NOW, decision=None,
    export=None,
)  # fmt: skip
ASK = {
    "requested_at": AT, "source_ref": "WO-1", "category": "maintenance",
    "amount_minor": 125_000, "currency": "INR", "evidence_ref": "bill/7",
}  # fmt: skip
UNDO = {"requested_at": AT, "reason": "wrong_site", "evidence_ref": "bill/8"}
POLICY = ExpensePolicy(limit_minor=500_000, currency="INR")
DECIDE = {
    "decided_at": AT,
    "verdict": "approve",
    "reason": "checked",
    "proof_id": str(PROOF),
}
SERVICE = "app.finance.expenses.routes.service."
HEADERS = {"Idempotency-Key": str(KEY)}
ROUTES: list[tuple[str, str, dict[str, Any], tuple[object, ...]]] = [
    ("expenses", "request_expense", ASK, ()),
    (f"expenses/{TARGET}/reversals", "request_reversal", UNDO, (TARGET,)),
    (f"expenses/{TARGET}/decision", "decide_expense", DECIDE, (TARGET,)),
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
    app.include_router(expense_router(access, reader, writer, POLICY))
    return TestClient(app)


@pytest.mark.parametrize(("path", "name", "body", "target"), ROUTES)
def test_each_command_uses_its_key_and_checks_the_login_twice(
    path: str, name: str, body: dict[str, Any], target: tuple[object, ...]
) -> None:
    calls: list[str] = []
    receipt = CommandReceipt(event_id=KEY, accepted_at=NOW)
    for created, status in ((True, 201), (False, 200)):
        done = Changed(ExpenseResult(receipt=receipt, expense=VIEW), created)
        with patch(SERVICE + name, return_value=done) as run:
            answer = client(calls).post("/api/v1/" + path, json=body, headers=HEADERS)
        assert (answer.status_code, answer.json()["expense"]["amount_minor"]) == (
            status,
            125_000,
        )
        given = run.call_args.args
        assert given[1:4] == ("synthetic", BINDING, KEY)
        assert target == (given[4:5] if target else ())
        assert target or given[-1] == POLICY
    assert calls == ["write"] * 4
    with patch(SERVICE + name) as run:
        assert client([]).post("/api/v1/" + path, json=body).status_code >= 400
    run.assert_not_called()


@pytest.mark.parametrize(
    ("route", "change"),
    [
        (0, {"amount_minor": 0}),
        (0, {"amount_minor": -5}),
        (0, {"amount_minor": 12.5}),
        (0, {"amount_minor": "125000"}),
        (0, {"currency": "rupees"}),
        (0, {"category": "salary"}),
        (0, {"source_ref": "Mrs. Rao said so"}),
        (0, {"evidence_ref": ""}),
        # Nobody chooses what a reversal takes back.
        (1, {"amount_minor": 1}),
        (1, {"reason": "It was wrong"}),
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


def test_expenses_are_read_live() -> None:
    calls: list[str] = []
    found = ExpenseList(expenses=(VIEW,))
    with patch(SERVICE + "read_expenses", return_value=found):
        answer = client(calls).get("/api/v1/expenses")
    assert (answer.status_code, len(answer.json()["expenses"])) == (200, 1)
    assert answer.headers["cache-control"] == "no-store"
    assert calls == ["read"] * 2


def test_nobody_both_enters_and_approves() -> None:
    roles = FixedRoles()
    for role in ("capture", "billing", "release", "manager", "checker", "approver"):
        for action in ("request", "export"):
            entered = roles.permits(role, "finance.expense." + action)
            assert entered == (role == "billing")
        assert roles.permits(role, "finance.expense.decide") == (role == "approver")
        assert roles.permits(role, "finance.expense.read") == (
            role in ("billing", "approver")
        )
