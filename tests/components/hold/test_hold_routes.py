from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.centre.guard.service import Readiness, combine
from app.centre.writer.contracts import ContactResult, HoldResult
from app.centre.writer.routes import loop_router
from app.centre.writer.service import Held
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused

KEY, LOOP, DEVICE = (UUID(int=i) for i in (50, 60, 70))
NOW = datetime(2026, 3, 30, 12, tzinfo=UTC)
BINDING = Binding(
    subject="synthetic",
    role="capture",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
HOLD = {
    "device_id": str(DEVICE),
    "observed_at": "2026-03-30T12:00:00Z",
    "policy_version": "lab-1",
    "kind": "tds",
    "value": "61",
    "unit": "ppm",
    "limit": "50",
}
CONTACT = {"device_id": str(DEVICE), "sequence": 4, "pending": 0}
RESULT = HoldResult.model_validate(
    {
        "receipt": {"event_id": KEY, "accepted_at": NOW},
        "hold_id": KEY,
        "loop_id": LOOP,
    }
)


def client(calls: list[str]) -> TestClient:
    def person(request: Request) -> tuple[str, Binding]:
        calls.append(request.method)
        return "synthetic", BINDING

    app = FastAPI()
    app.add_exception_handler(Refused, refused)
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    app.include_router(loop_router(access, person))
    return TestClient(app)


def test_hold_uses_the_key_and_checks_the_login_twice() -> None:
    calls: list[str] = []
    for created, status in ((True, 201), (False, 200)):
        with patch(
            "app.centre.writer.routes.service.record_hold",
            return_value=Held(RESULT, created),
        ) as record:
            answer = client(calls).post(
                f"/api/v1/loops/{LOOP}/holds",
                json=HOLD,
                headers={"Idempotency-Key": str(KEY)},
            )
        assert (answer.status_code, answer.json()["hold_id"]) == (status, str(KEY))
        assert record.call_args.args[1:5] == ("synthetic", BINDING, KEY, LOOP)
    assert calls == ["POST"] * 4


def test_contact_is_never_cached() -> None:
    result = ContactResult(
        loop_id=LOOP,
        loop_version=1,
        readiness="released",
        checked_at=NOW,
        lease_until=NOW + timedelta(seconds=30),
        released=(),
    )
    calls: list[str] = []
    with patch(
        "app.centre.writer.routes.service.renew_contact", return_value=result
    ) as renew:
        answer = client(calls).post(f"/api/v1/loops/{LOOP}/contact", json=CONTACT)
    assert answer.status_code == 200 and answer.json()["readiness"] == "released"
    assert answer.headers["cache-control"] == "no-store"
    assert renew.call_args.args[1:4] == ("synthetic", BINDING, LOOP)
    assert calls == ["POST"] * 2


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("holds", {**HOLD, "value": "-1"}),
        ("holds", {**HOLD, "observed_at": "2026-03-30T12:00:00"}),
        ("holds", {**HOLD, "policy_version": ""}),
        ("holds", {**HOLD, "release": True}),
        ("contact", {**CONTACT, "sequence": 0}),
        ("contact", {**CONTACT, "pending": -1}),
        ("contact", {**CONTACT, "pending": None}),
        ("contact", {**CONTACT, "lease_until": "2099-01-01T00:00:00Z"}),
    ],
)
def test_invalid_reports_are_refused(path: str, body: dict[str, Any]) -> None:
    answer = client([]).post(
        f"/api/v1/loops/{LOOP}/{path}",
        json=body,
        headers={"Idempotency-Key": str(KEY)},
    )
    assert answer.status_code == 422


@pytest.mark.parametrize(
    ("loop", "blocked", "shown"),
    [
        ("released", None, "released"),
        ("released", "held", "held"),
        ("released", "unknown", "unknown"),
        ("stale", "held", "held"),
        ("held", "unknown", "held"),
        ("unknown", None, "unknown"),
    ],
)
def test_a_block_only_takes_readiness_away(
    loop: Readiness, blocked: Readiness | None, shown: Readiness
) -> None:
    assert combine(loop, blocked) == shown


def test_only_chairside_staff_can_report_and_nobody_can_release() -> None:
    roles = FixedRoles()
    for action in ("loop.hold", "loop.contact"):
        assert roles.permits("capture", action)
        assert not roles.permits("billing", action)
        assert not roles.permits("manager", action)
    assert not any(
        roles.permits(role, "loop.release")
        for role in ("capture", "billing", "manager")
    )
