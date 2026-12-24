"""Nothing is shown without its audit row, and only reads leave one."""

from collections.abc import Iterator
from time import time
from unittest.mock import MagicMock, patch
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError

from app.events import reads
from app.identity.access import Binding
from app.identity.oidc import Challenge, Identity, Settings
from app.identity.routes import create_identity_app
from app.identity.scope import Scope
from app.identity.sessions import Session, Sessions
from app.sessions.lifecycle import Refused

ORIGIN = "https://app.example"
BINDING = Binding(
    subject="synthetic",
    role="manager",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
DIGEST = UUID(int=60)
URL = f"/api/v1/digests/{DIGEST}"
READ = "app.reporting.digest.routes.service.read_digest"
SECRET = "SITE-SECRET"


@pytest.fixture
def client() -> Iterator[TestClient]:
    settings = Settings(
        issuer="https://id.example",
        client_id="client",
        origin=ORIGIN,
        bindings=(BINDING,),
    )
    sessions, challenge = Sessions(), Challenge()
    pending = sessions.issue(challenge)
    sessions.consume(pending, challenge.state)
    session = Session(Identity("synthetic", time() + 1000), BINDING)
    with patch("app.identity.routes.Sessions", return_value=sessions):
        app = create_identity_app(settings, create_engine("sqlite://"))
    with TestClient(app, base_url=ORIGIN) as test:
        test.cookies.set("__Host-di-care", sessions.issue(session, pending))
        test.headers.update({"Origin": ORIGIN, "X-CSRF-Token": session.csrf})
        yield test


@pytest.fixture
def record() -> Iterator[MagicMock]:
    with patch("app.identity.routes.reads.record") as fake:
        yield fake


def saved(record: MagicMock) -> list[tuple[object, ...]]:
    return [call.args[1:] for call in record.call_args_list]


def test_a_shown_document_is_recorded_once(
    client: TestClient, record: MagicMock
) -> None:
    found = MagicMock(week_start="2026-01-05", revision=1)
    with (
        patch(READ, return_value=found),
        patch("app.reporting.digest.routes.service.to_pdf", return_value=b"%PDF"),
    ):
        assert client.get(f"{URL}/pdf").content == b"%PDF"
    assert saved(record) == [(BINDING, "readDigestPdf", str(DIGEST), "allowed")]


@pytest.mark.parametrize(
    ("raised", "status", "rows"),
    [
        (Refused(404, "not_found"), 404, ["denied"]),
        (PermissionError(), 403, ["denied"]),
        (Refused(403, "forbidden"), 403, ["denied"]),
        (OperationalError("x", {}, Exception()), 503, []),
        (Refused(409, "stale_revision"), 409, []),
    ],
)
def test_a_refusal_is_recorded_and_an_outage_is_not(
    client: TestClient, record: MagicMock, raised: Exception, status: int, rows: list[str]
) -> None:  # fmt: skip
    with patch(READ, side_effect=raised):
        assert client.get(URL).status_code == status
    assert [row[-1] for row in saved(record)] == rows


@pytest.mark.parametrize(
    "failure", [OperationalError("x", {}, Exception()), PermissionError()]
)
def test_nothing_is_shown_without_its_row(
    client: TestClient, record: MagicMock, failure: Exception
) -> None:
    record.side_effect = failure
    found = MagicMock(week_start=SECRET, revision=1)
    with (
        patch(READ, return_value=found),
        patch(
            "app.reporting.digest.routes.service.to_pdf", return_value=SECRET.encode()
        ),
    ):
        answer = client.get(f"{URL}/pdf")
    assert answer.status_code in (403, 503)
    assert SECRET not in answer.text + str(answer.headers)


def test_only_scoped_reads_are_recorded(client: TestClient, record: MagicMock) -> None:
    assert client.get("/api/v1/digests/not-an-id").status_code == 422
    assert client.post("/api/v1/auth/logout").status_code == 204
    assert client.get(URL).status_code == 401
    assert client.get("/api/v1/nothing").status_code == 404
    assert saved(record) == []


def test_every_route_with_a_scope_has_a_name_that_the_table_accepts(
    client: TestClient,
) -> None:
    paths = client.get("/api/v1/identity/openapi.json").json()["paths"]
    names = [path["get"]["operationId"] for path in paths.values() if "get" in path]
    assert len(names) > 25
    assert all(len(name) <= 80 for name in names)


def test_the_row_fails_closed_for_an_allowed_read_only() -> None:
    """This engine is not PostgreSQL, so no row can be written."""
    engine = create_engine("sqlite://")
    with pytest.raises(PermissionError):
        reads.record(engine, BINDING, "readDigest", str(DIGEST), "allowed")
    reads.record(engine, BINDING, "readDigest", str(DIGEST), "denied")
