from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine

from app.identity.access import _ROLES, Access, Binding, FixedRoles
from app.identity.oidc import Settings
from app.identity.scope import Scope
from app.people.contracts import People, Role
from app.people.routes import people_router
from app.people.service import _state
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused

NOW = datetime(2026, 3, 30, 12, tzinfo=UTC)
BINDING = Binding(
    subject="synthetic",
    role="admin",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
KEY = {"Idempotency-Key": str(UUID(int=9))}
SERVICE = "app.people.routes.service."
ASK = {
    "requested_at": NOW.isoformat(),
    "account": "cato-1",
    "person_name": " Cato ",
    "role": "capture",
    "starts_at": NOW.isoformat(),
    "expires_at": (NOW + timedelta(days=30)).isoformat(),
    "reason": "new_nurse",
}


def client(calls: list[str]) -> TestClient:
    def caller(name: str) -> Any:
        def check(request: Request) -> tuple[str, Binding]:
            calls.append(name)
            return "synthetic", BINDING

        return check

    app = FastAPI()
    app.add_exception_handler(Refused, refused)
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    app.include_router(people_router(access, caller("read"), caller("write")))
    return TestClient(app)


def test_every_role_can_be_asked_for() -> None:
    from typing import get_args

    # The head office has a request of its own.
    assert {*get_args(Role), "headoffice"} == set(_ROLES)


def test_the_login_is_checked_before_and_after_a_read() -> None:
    calls: list[str] = []
    found = People(requests=(), grants=(), more=False)
    with patch(SERVICE + "read_people", return_value=found):
        assert client(calls).get("/api/v1/people").json() == found.model_dump(
            mode="json"
        )
    assert calls == ["read"] * 2


@pytest.mark.parametrize(
    "change",
    [
        {"role": "owner"},
        {"account": "with space"},
        {"account": ""},
        {"person_name": "  "},
        {"expires_at": NOW.isoformat()},
        {"expires_at": (NOW + timedelta(days=367)).isoformat()},
        {"starts_at": "2026-03-30T12:00:00"},
        {"site_id": str(UUID(int=3))},
    ],
)
def test_invalid_requests_never_reach_the_service(change: dict[str, str]) -> None:
    with patch(SERVICE + "request_access") as run:
        answer = client([]).post(
            "/api/v1/access-requests", json={**ASK, **change}, headers=KEY
        )
    assert answer.status_code == 422
    run.assert_not_called()


def test_the_head_office_has_a_request_without_a_role() -> None:
    body = {name: value for name, value in ASK.items() if name != "role"}
    for wrong in (
        ASK,
        {**body, "account": ""},
        {**body, "expires_at": (NOW + timedelta(days=367)).isoformat()},
    ):
        with patch(SERVICE + "request_access") as run:
            answer = client([]).post(
                "/api/v1/head-office-requests", json=wrong, headers=KEY
            )
        assert answer.status_code == 422
        run.assert_not_called()


def test_each_command_needs_its_key() -> None:
    for path in (
        "access-requests",
        "head-office-requests",
        f"access-grants/{UUID(int=7)}/end",
    ):
        assert client([]).post(f"/api/v1/{path}", json=ASK).status_code == 422


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, "active"),
        ({"revoked_at": NOW}, "ended"),
        ({"expires_at": NOW}, "expired"),
        ({"starts_at": NOW + timedelta(hours=1)}, "planned"),
        ({"sync_state": "stale"}, "waiting"),
        ({"model_version": "old"}, "waiting"),
    ],
)
def test_a_grant_works_only_once_the_service_confirmed_it(
    changes: dict[str, Any], expected: str
) -> None:
    row = SimpleNamespace(
        **{
            "revoked_at": None,
            "starts_at": NOW,
            "expires_at": NOW + timedelta(days=1),
            "sync_state": "synced",
            "model_version": "m",
            **changes,
        }
    )
    assert _state(row, "m", NOW) == expected
    if expected == "waiting":
        assert _state(row, None, NOW) == "active"


def test_bindings_come_from_one_source_only() -> None:
    base = dict(
        origin="https://care.example", issuer="https://login.example/r", client_id="c"
    )
    held = [BINDING.model_dump()]
    assert Settings.model_validate({**base, "bindings": held}).assignments == "file"
    Settings.model_validate({**base, "assignments": "database"})
    for wrong in ({}, {"assignments": "database", "bindings": held}):
        with pytest.raises(ValidationError, match="Bindings belong"):
            Settings.model_validate({**base, **wrong})
