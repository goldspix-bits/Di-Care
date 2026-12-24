from datetime import UTC, datetime
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.audit.contracts import AuditPage
from app.audit.routes import audit_router
from app.audit.service import _before
from app.identity.access import _ROLES, Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused

NOW = datetime(2026, 3, 30, 12, tzinfo=UTC)
BINDING = Binding(
    subject="synthetic",
    role="auditor",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
SEARCH = "app.audit.routes.service.search"


def client(calls: list[str]) -> TestClient:
    def reader(request: Request) -> tuple[str, Binding]:
        calls.append("read")
        return "synthetic", BINDING

    app = FastAPI()
    app.add_exception_handler(Refused, refused)
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    app.include_router(audit_router(access, reader))
    return TestClient(app)


def test_every_filter_reaches_the_search_and_the_login_is_checked_twice() -> None:
    calls: list[str] = []
    page = AuditPage(since=NOW, until=NOW, rows=(), next=None)
    who = UUID(int=9)
    with patch(SEARCH, return_value=page) as run:
        answer = client(calls).get(
            "/api/v1/audit",
            params={
                "since": "2026-03-30T12:00:00Z",
                "until": "2026-03-30T12:00:00Z",
                "person": str(who),
                "object_ref": "D-1",
                "patient": str(who),
                "refused_only": "true",
                "before": "x",
            },
        )
    assert (answer.status_code, answer.json()["rows"]) == (200, [])
    assert run.call_args.args[1:] == (
        "synthetic", BINDING, NOW, NOW, who, "D-1", who, True, "x",
    )  # fmt: skip
    assert calls == ["read"] * 2


@pytest.mark.parametrize(
    "query", ["since=2026-03-30T12:00:00", "person=me", "object_ref=", "patient=1"]
)
def test_invalid_filters_are_refused(query: str) -> None:
    with patch(SEARCH) as run:
        assert client([]).get(f"/api/v1/audit?{query}").status_code == 422
    run.assert_not_called()


@pytest.mark.parametrize(
    "value",
    [
        "",
        "2026-03-30T12:00:00|read|1",
        "2026-03-30T12:00:00+00:00|other|1",
        "2026-03-30T12:00:00+00:00|read|0",
        "2026-03-30T12:00:00+00:00|read|x",
        f"2026-03-30T12:00:00+00:00|read|{2**63}",
    ],
)
def test_a_changed_page_mark_is_refused(value: str) -> None:
    with pytest.raises(Refused):
        _before(value)


def test_a_page_mark_is_read() -> None:
    assert _before(None) == (None, None, None)
    assert _before("2026-03-30T12:00:00+00:00|read|7") == (NOW, "read", 7)


def test_an_auditor_only_searches() -> None:
    assert [role for role, held in _ROLES.items() if "audit.search" in held] == [
        "auditor"
    ]
    assert _ROLES["auditor"] == {"audit.search", "context.select", "site.read"}
