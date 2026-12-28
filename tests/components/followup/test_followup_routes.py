from datetime import UTC, date, datetime
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.followup.contracts import (
    BookedSession,
    BookingHistory,
    FollowUp,
    FollowUpList,
    FollowUpResult,
    FollowUpWithHistory,
    Incident,
    IncidentResult,
    ResolveRequest,
)
from app.followup.routes import followup_router
from app.followup.service import Opened, Stepped, resolve_follow_up
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.contracts import CommandReceipt
from app.sessions.lifecycle import Refused, State
from app.sessions.routes import refused

KEY, SESSION, TARGET, OWNER = (UUID(int=i) for i in (50, 60, 70, 80))
NOW = datetime(2026, 3, 30, 12, tzinfo=UTC)
AT = "2026-03-30T12:00:00Z"
BINDING = Binding(
    subject="synthetic",
    role="capture",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
BOOKED = BookedSession(
    session_id=SESSION, source_booking_id="B1", service_date=date(2026, 3, 30),
    shift_code="AM", state=State.MISSED,
)  # fmt: skip
VIEW = FollowUp(
    follow_up_id=TARGET, incident_id=KEY, session=BOOKED, revision=1, state="open",
    owner_id=OWNER, due_at=NOW, action="rebook", reason=None, proposed_on=None,
    replacement=None, decided_by=OWNER, decided_at=NOW,
)  # fmt: skip
INCIDENT = Incident(
    incident_id=KEY, task_id=None, reason="loop_down", opened_at=NOW, opened_by=OWNER,
    follow_ups=(FollowUpWithHistory(**dict(VIEW), history=()),),
)  # fmt: skip
RECEIPT = CommandReceipt(event_id=KEY, accepted_at=NOW)
AFFECTED = {
    "session_id": str(SESSION), "owner_id": str(OWNER), "due_at": AT, "action": "rebook",
}  # fmt: skip
OPEN = {"opened_at": AT, "reason": "loop_down", "sessions": [AFFECTED]}
PLAN = {
    "planned_at": AT, "previous_revision": 1, "owner_id": str(OWNER), "due_at": AT,
    "action": "rebook", "proposal": {"service_date": "2026-04-01"},
}  # fmt: skip
RESOLVE = {
    "resolved_at": AT, "previous_revision": 1, "resolution": "done",
    "reason": "seen_by_doctor",
}  # fmt: skip
SERVICE = "app.followup.routes.service."
HEADERS = {"Idempotency-Key": str(KEY)}
ROUTES: list[tuple[str, str, dict[str, Any]]] = [
    ("incidents", "open_incident", OPEN),
    (f"follow-ups/{TARGET}/plan", "plan_follow_up", PLAN),
    (f"follow-ups/{TARGET}/resolve", "resolve_follow_up", RESOLVE),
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
    app.include_router(followup_router(access, reader, writer))
    return TestClient(app)


@pytest.mark.parametrize(("path", "name", "body"), ROUTES)
def test_each_command_uses_its_key_and_checks_the_login_twice(
    path: str, name: str, body: dict[str, Any]
) -> None:
    calls: list[str] = []
    for created, status in ((True, 201), (False, 200)):
        done: Opened | Stepped = Stepped(
            FollowUpResult(receipt=RECEIPT, follow_up=VIEW), created
        )
        if name == "open_incident":
            done = Opened(IncidentResult(receipt=RECEIPT, incident=INCIDENT), created)
        with patch(SERVICE + name, return_value=done) as run:
            answer = client(calls).post("/api/v1/" + path, json=body, headers=HEADERS)
        assert (answer.status_code, answer.json()["receipt"]["event_id"]) == (
            status,
            str(KEY),
        )
        given = run.call_args.args
        assert given[1:4] == ("synthetic", BINDING, KEY)
        assert name == "open_incident" or given[4] == TARGET
    assert calls == ["write"] * 4
    with patch(SERVICE + name) as run:
        assert client([]).post("/api/v1/" + path, json=body).status_code >= 400
    run.assert_not_called()


@pytest.mark.parametrize(
    ("route", "change"),
    [
        (0, {"sessions": []}),
        (0, {"sessions": [AFFECTED, AFFECTED]}),
        (0, {"sessions": [{**AFFECTED, "owner_id": None}]}),
        (0, {"sessions": [{**AFFECTED, "due_at": None}]}),
        (0, {"reason": "The loop was down"}),
        (1, {"previous_revision": 0}),
        (1, {"proposal": {"session_id": str(SESSION)}}),
        # Only the resolve route ends a follow-up.
        (1, {"resolution": "done"}),
        (2, {"resolution": "proposed"}),
        (2, {"reason": None}),
    ],
)
def test_an_unclear_command_is_refused(route: int, change: dict[str, Any]) -> None:
    path, name, body = ROUTES[route]
    with patch(SERVICE + name) as run:
        answer = client([]).post(
            "/api/v1/" + path, json={**body, **change}, headers=HEADERS
        )
    assert answer.status_code == 422
    run.assert_not_called()


def test_follow_ups_are_read_live() -> None:
    calls: list[str] = []
    found = FollowUpList(
        as_of=NOW, follow_ups=(VIEW,), unassigned=(BOOKED,), more=False
    )
    with (
        patch(SERVICE + "read_follow_ups", return_value=found),
        patch(SERVICE + "read_incident", return_value=INCIDENT),
    ):
        for path in ("follow-ups", f"incidents/{KEY}"):
            answer = client(calls).get("/api/v1/" + path)
            assert answer.status_code == 200
            assert answer.headers["cache-control"] == "no-store"
    assert calls == ["read"] * 4


def test_resolving_asks_for_its_own_right() -> None:
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    body = ResolveRequest.model_validate(RESOLVE)
    with patch.object(Access, "read", side_effect=PermissionError) as read:
        with pytest.raises(PermissionError):
            resolve_follow_up(access, "synthetic", BINDING, KEY, TARGET, body)
    read.assert_called_once_with("synthetic", BINDING, "followup.resolve")


def test_only_the_care_team_resolves() -> None:
    roles = FixedRoles()
    for role in (
        "capture",
        "technician",
        "stores",
        "billing",
        "release",
        "manager",
        "checker",
        "approver",
    ):
        works = role in ("capture", "technician", "manager")
        assert roles.permits(role, "followup.read") == works
        assert roles.permits(role, "followup.record") == works
        assert roles.permits(role, "followup.resolve") == (role == "capture")


def test_the_way_of_a_booking_is_read_live() -> None:
    calls: list[str] = []
    found = BookingHistory(bookings=(BOOKED,), moves=())
    with patch("app.followup.service.read_history", return_value=found) as run:
        answer = client(calls).get(f"/api/v1/sessions/{SESSION}/bookings")
    assert (answer.status_code, answer.json()["moves"]) == (200, [])
    assert answer.headers["cache-control"] == "no-store"
    assert run.call_args.args[1:] == ("synthetic", BINDING, SESSION)
    assert calls == ["read"] * 2


def test_a_resolution_from_before_keeps_its_exact_content() -> None:
    body = ResolveRequest.model_validate(RESOLVE).model_dump(mode="json")
    assert ("session_state" in body) == ("session_state" in RESOLVE)
    seen = ResolveRequest.model_validate({**RESOLVE, "session_state": "missed"})
    assert seen.model_dump(mode="json")["session_state"] == "missed"
