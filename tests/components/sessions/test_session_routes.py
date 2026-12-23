from collections.abc import Iterator
from datetime import UTC, date, datetime
from time import time
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.events.service import CommandDenied
from app.identity.access import Binding
from app.identity.oidc import Challenge, Identity, Settings
from app.identity.routes import create_identity_app
from app.identity.scope import Scope
from app.identity.sessions import Session, Sessions
from app.sessions.contracts import CommandReceipt, CommitResult, ImportBatch
from app.sessions.lifecycle import Refused
from app.sessions.service import Committed

ORIGIN = "https://app.example"
KEY = str(UUID(int=50))
BINDING = Binding(
    subject="synthetic",
    role="capture",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
SESSION = Session(Identity("synthetic", time() + 1000), BINDING)
START = {
    "occurred_at": "2026-01-05T06:30:00Z",
    "station_id": str(UUID(int=4)),
    "loop_id": str(UUID(int=5)),
    "loop_version": 1,
    "patient_confirmed": True,
}
URL = f"/api/v1/sessions/{UUID(int=60)}/start"


@pytest.fixture
def client() -> Iterator[TestClient]:
    settings = Settings(
        issuer="https://id.example",
        client_id="client",
        origin=ORIGIN,
        bindings=(BINDING,),
    )
    sessions = Sessions()
    challenge = Challenge()
    pending = sessions.issue(challenge)
    sessions.consume(pending, challenge.state)
    with patch("app.identity.routes.Sessions", return_value=sessions):
        app = create_identity_app(settings, create_engine("sqlite://"))
    with TestClient(app, base_url=ORIGIN) as test:
        test.cookies.set("__Host-di-care", sessions.issue(SESSION, pending))
        test.headers.update(
            {"Origin": ORIGIN, "X-CSRF-Token": SESSION.csrf, "Idempotency-Key": KEY}
        )
        yield test


def test_writes_require_session_origin_and_csrf(client: TestClient) -> None:
    with patch("app.sessions.routes.service.start_session") as start:
        for headers in ({"Origin": "https://other.example"}, {"X-CSRF-Token": "wrong"}):
            result = client.post(URL, json=START, headers={"If-Match": "1", **headers})
            assert result.status_code == 403
        client.cookies.clear()
        assert (
            client.post(URL, json=START, headers={"If-Match": "1"}).status_code == 401
        )
        assert not start.called


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"If-Match": "0"},
        {"If-Match": "*"},
        {"If-Match": "9223372036854775808"},
        {"If-Match": "1", "Idempotency-Key": "not-a-uuid"},
    ],
)
def test_commands_need_a_version_and_key(
    client: TestClient, headers: dict[str, str]
) -> None:
    with patch("app.sessions.routes.service.start_session") as start:
        assert client.post(URL, json=START, headers=headers).status_code == 422
        assert not start.called


@pytest.mark.parametrize(
    ("refusal", "status", "retry"),
    [
        (Refused(409, "release_held"), 409, "never"),
        (Refused(409, "stale_version", retry="after_refresh"), 409, "after_refresh"),
        (Refused(404, "not_found"), 404, "never"),
        (Refused(422, "reversed_times", ("occurred_at",)), 422, "never"),
    ],
)
def test_refusals_use_the_shared_error(
    client: TestClient, refusal: Refused, status: int, retry: str
) -> None:
    with patch("app.sessions.routes.service.start_session", side_effect=refusal):
        result = client.post(URL, json=START, headers={"If-Match": '"3"'})
    body = result.json()
    assert result.status_code == status
    assert UUID(body.pop("correlation_id"))
    assert body == {
        "code": refusal.code,
        "retry": retry,
        "fields": list(refusal.fields),
    }
    assert result.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(("created", "status"), [(True, 201), (False, 200)])
def test_commit_reports_new_and_repeated_results(
    client: TestClient, created: bool, status: int
) -> None:
    now = datetime(2026, 1, 5, tzinfo=UTC)
    result = CommitResult(
        receipt=CommandReceipt(event_id=UUID(KEY), accepted_at=now),
        batch=ImportBatch(
            id=UUID(KEY),
            source="register",
            source_date=date(2026, 1, 5),
            received_at=now,
            checksum="0" * 64,
        ),
        bookings=6,
    )
    query = "?source_date=2026-01-05&occurred_at=2026-01-05T00:00:00Z"
    headers = {"X-Roster-SHA256": "0" * 64, "Content-Type": "text/csv"}
    with patch(
        "app.sessions.routes.service.commit_roster",
        return_value=Committed(result, created),
    ) as commit:
        response = client.post(
            "/api/v1/rosters/commit" + query, content=b"raw", headers=headers
        )
        assert response.status_code == status and response.json()["bookings"] == 6
        assert commit.call_args.args[1:6] == (
            "synthetic",
            BINDING,
            UUID(KEY),
            b"raw",
            "0" * 64,
        )
        for change, code in (
            ({"Content-Type": "application/json"}, 415),
            ({"X-Roster-SHA256": None}, 422),
        ):
            sent: dict[str, Any] = {**headers, **change}
            refused = client.post(
                "/api/v1/rosters/commit" + query,
                content=b"raw",
                headers={k: v for k, v in sent.items() if v is not None},
            )
            assert refused.status_code == code
        large = client.post(
            "/api/v1/rosters/commit" + query,
            content=b"x" * (1024 * 1024 + 1),
            headers=headers,
        )
        assert large.status_code == 413
        assert commit.call_count == 1


def test_unknown_receipt_is_not_found(client: TestClient) -> None:
    with patch("app.sessions.routes.read_receipt", side_effect=CommandDenied):
        assert client.get(f"/api/v1/receipts/{KEY}").status_code == 404
    with patch("app.sessions.routes.read_receipt", side_effect=PermissionError):
        assert client.get(f"/api/v1/receipts/{KEY}").status_code == 403


def test_logout_during_work_withholds_the_result(client: TestClient) -> None:
    def end_login(*args: object) -> None:
        client.post("/api/v1/auth/logout")

    with patch("app.sessions.routes.service.start_session", side_effect=end_login):
        result = client.post(URL, json=START, headers={"If-Match": "1"})
    assert result.status_code == 401
