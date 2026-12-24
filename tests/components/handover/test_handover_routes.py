from datetime import UTC, date, datetime
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.centre.handover.contracts import (
    CheckResult,
    CloseTaskResult,
    Resource,
    ShiftReadiness,
)
from app.centre.handover.routes import handover_router
from app.centre.handover.service import Checked, Closed
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.contracts import CommandReceipt
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused

KEY, TASK, RECIPE = (UUID(int=i) for i in (50, 60, 70))
NOW = datetime(2026, 3, 30, 12, tzinfo=UTC)
AT, DUE = "2026-03-30T12:00:00Z", "2026-03-30T16:00:00Z"
DAY = date(2026, 3, 31)
SHIFT = "/api/v1/shifts/2026-03-31/AM"
BINDING = Binding(
    subject="synthetic",
    role="manager",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
UNKNOWN = Resource(status="unknown", need=None, have=None, short=0)
VIEW = ShiftReadiness(
    service_date=DAY, shift_code="AM", as_of=NOW, revision=1, recipe_id=None,
    bookings=None, stations=UNKNOWN, kits=UNKNOWN, staff=UNKNOWN, loops=(),
    missing_readings=(), gaps=("roster_missing",), tasks=(),
)  # fmt: skip
OWNED = {
    "kind": "gap",
    "reason": "roster_missing",
    "owner_id": str(KEY),
    "due_at": DUE,
}
CHECK: dict[str, Any] = {
    "checked_at": AT,
    "previous_revision": 0,
    "staff": {"present": 5, "needed": 6},
    "tasks": [OWNED],
}
CLOSE = {"closed_at": AT, "outcome": "done"}
RECEIPT = CommandReceipt(event_id=KEY, accepted_at=NOW)
SERVICE = "app.centre.handover.routes.service."
HEADERS = {"Idempotency-Key": str(KEY)}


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
    app.include_router(handover_router(access, reader, writer))
    return TestClient(app)


def test_a_shift_is_read_live() -> None:
    calls: list[str] = []
    with patch(SERVICE + "read_shift", return_value=VIEW) as read:
        answer = client(calls).get(f"{SHIFT}/readiness?recipe_id={RECIPE}")
        assert client([]).get("/api/v1/shifts/today/AM/readiness").status_code == 422
    assert (answer.status_code, answer.json()["bookings"]) == (200, None)
    assert answer.headers["cache-control"] == "no-store"
    assert read.call_args.args[1:] == ("synthetic", BINDING, DAY, "AM", RECIPE)
    assert calls == ["read"] * 2


def test_commands_use_the_key_and_check_the_login_twice() -> None:
    calls: list[str] = []
    for created, status in ((True, 201), (False, 200)):
        saved = Checked(CheckResult(receipt=RECEIPT, shift=VIEW), created)
        with patch(SERVICE + "record_check", return_value=saved) as run:
            answer = client(calls).post(SHIFT + "/checks", json=CHECK, headers=HEADERS)
        assert (answer.status_code, answer.json()["shift"]["revision"]) == (status, 1)
        assert run.call_args.args[1:6] == ("synthetic", BINDING, KEY, DAY, "AM")
        closed = Closed(CloseTaskResult(receipt=RECEIPT, task_id=TASK), created)
        with patch(SERVICE + "close_task", return_value=closed) as run:
            answer = client(calls).post(
                f"/api/v1/handover-tasks/{TASK}/close", json=CLOSE, headers=HEADERS
            )
        assert (answer.status_code, answer.json()["task_id"]) == (status, str(TASK))
        assert run.call_args.args[1:5] == ("synthetic", BINDING, KEY, TASK)
    assert calls == ["write"] * 8


@pytest.mark.parametrize(
    "change",
    [
        {"previous_revision": -1},
        {"previous_revision": "0"},
        {"staff": {"present": 5}},
        {"staff": {"present": -1, "needed": 6}},
        {"tasks": [{**OWNED, "owner_id": None}]},
        {"tasks": [{**OWNED, "due_at": None}]},
        {"tasks": [{**OWNED, "due_at": "2026-03-30T16:00:00"}]},
        {"tasks": [{**OWNED, "kind": "note"}]},
        {"gaps": []},
    ],
)
def test_an_incomplete_check_is_refused(change: dict[str, Any]) -> None:
    with patch(SERVICE + "record_check") as run:
        answer = client([]).post(
            SHIFT + "/checks", json={**CHECK, **change}, headers=HEADERS
        )
    assert answer.status_code == 422
    run.assert_not_called()


def test_a_check_needs_a_key() -> None:
    with patch(SERVICE + "record_check") as run:
        answer = client([]).post(SHIFT + "/checks", json=CHECK)
    assert answer.status_code >= 400
    run.assert_not_called()


def test_only_the_care_team_closes_clinical_work() -> None:
    roles = FixedRoles()
    for action in ("handover.read", "handover.record", "handover.close"):
        assert roles.permits("manager", action) and roles.permits("capture", action)
        assert not roles.permits("billing", action)
    assert roles.permits("capture", "handover.close_clinical")
    for role in ("technician", "stores", "manager", "billing", "release"):
        assert not roles.permits(role, "handover.close_clinical")
