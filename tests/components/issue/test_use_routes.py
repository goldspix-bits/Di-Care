import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from time import time
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.identity.access import Binding
from app.identity.oidc import Challenge, Identity, Settings
from app.identity.routes import create_identity_app
from app.identity.scope import Scope
from app.identity.sessions import Session, Sessions
from app.sessions.lifecycle import Refused
from app.stock.issue.contracts import SerialView, UseResult
from app.stock.issue.service import Recorded

ORIGIN = "https://app.example"
KEY = UUID(int=50)
SESSION_ID = UUID(int=60)
URL = f"/api/v1/sessions/{SESSION_ID}/uses"
BINDING = Binding(
    subject="synthetic",
    role="capture",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
SESSION = Session(Identity("synthetic", time() + 1000), BINDING)
BODY = {
    "occurred_at": "2026-01-05T06:30:00Z",
    "serial": "syn-1",
    "serial_version": 0,
    "capture": "barcode",
    "kit": {
        "recipe_id": str(UUID(int=70)),
        "components": [
            {
                "line_id": str(UUID(int=71)),
                "lot_id": str(UUID(int=72)),
                "quantity": "1",
            }
        ],
    },
}
RESULT = UseResult.model_validate(
    {
        "receipt": {"event_id": KEY, "accepted_at": datetime(2026, 1, 5, tzinfo=UTC)},
        "use": {
            "use_id": UUID(int=80),
            "session_id": SESSION_ID,
            "serial_id": UUID(int=81),
            "serial": "SYN-1",
            "use_no": 1,
            "max_uses": 1,
            "ownership": "FIRST",
            "capture": "barcode",
            "verification": "operator_lot",
            "occurred_at": datetime(2026, 1, 5, tzinfo=UTC),
            "recorded_at": datetime(2026, 1, 5, tzinfo=UTC),
            "components": [],
            "movements": [{"kind": "issue", "lot_id": UUID(int=82), "quantity": "-1"}],
        },
        "session": {
            "session_id": SESSION_ID,
            "booking_id": UUID(int=61),
            "source_booking_id": "BK",
            "service_date": "2026-01-05",
            "shift_code": "AM",
            "patient_ref": "P",
            "patient_id": UUID(int=62),
            "booked_service": "HD",
            "payer_code": "SELF",
            "state": "started",
            "version": 2,
            "station_id": None,
            "loop_version": None,
            "started_at": None,
            "ended_at": None,
            "reason": None,
            "opened": [],
            "disposition": None,
        },
    }
)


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
    with (
        patch("app.identity.routes.reads.record"),
        TestClient(app, base_url=ORIGIN) as test,
    ):
        test.cookies.set("__Host-di-care", sessions.issue(SESSION, pending))
        test.headers.update(
            {
                "Origin": ORIGIN,
                "X-CSRF-Token": SESSION.csrf,
                "Idempotency-Key": str(KEY),
                "If-Match": '"2"',
            }
        )
        yield test


def test_use_needs_session_origin_csrf_and_both_versions(client: TestClient) -> None:
    with patch("app.stock.issue.routes.service.record_use") as record:
        for headers in ({"Origin": "https://other.example"}, {"X-CSRF-Token": "wrong"}):
            assert client.post(URL, json=BODY, headers=headers).status_code == 403
        assert client.post(URL, json=BODY, headers={"If-Match": "*"}).status_code == 422
        unversioned = {k: v for k, v in BODY.items() if k != "serial_version"}
        assert client.post(URL, json=unversioned).status_code == 422
        client.cookies.clear()
        assert client.post(URL, json=BODY).status_code == 401
        assert not record.called


def test_new_use_is_created_and_a_replay_is_not(client: TestClient) -> None:
    for created, status in ((True, 201), (False, 200)):
        with patch(
            "app.stock.issue.routes.service.record_use",
            return_value=Recorded(RESULT, created),
        ) as record:
            response = client.post(URL, json=BODY)
        assert response.status_code == status
        assert response.json()["use"]["movements"][0]["quantity"] == "-1"
        _, subject, binding, key, session_id, version, body = record.call_args.args
        assert (subject, binding, key) == ("synthetic", BINDING, KEY)
        assert (session_id, version, body.serial) == (SESSION_ID, 2, "SYN-1")


def test_refusal_keeps_its_code_field_and_retry_advice(client: TestClient) -> None:
    error = Refused(409, "serial_changed", ("serial",), "after_refresh")
    with patch("app.stock.issue.routes.service.record_use", side_effect=error):
        response = client.post(URL, json=BODY)
    assert response.status_code == 409
    detail = response.json()
    assert (detail["code"], detail["fields"], detail["retry"]) == (
        "serial_changed",
        ["serial"],
        "after_refresh",
    )


def test_logout_during_the_write_hides_the_result(client: TestClient) -> None:
    def leave(*_: Any) -> Recorded:
        client.post("/api/v1/auth/logout")
        return Recorded(RESULT, True)

    with patch("app.stock.issue.routes.service.record_use", side_effect=leave):
        response = client.post(URL, json=BODY)
    assert response.status_code == 401
    assert "use" not in response.json()


def test_scanned_path_is_normalised_and_bounded(client: TestClient) -> None:
    view = SerialView(
        serial_id=UUID(int=81),
        serial="SYN-1",
        owner="BYO",
        state="AVAILABLE",
        version=0,
        uses=0,
        max_uses=1,
        in_use=False,
        patient_id=None,
        item_code=None,
        lot_code=None,
        expiry=None,
    )
    with patch("app.stock.issue.routes.service.read_serial", return_value=view) as read:
        assert client.get("/api/v1/serials/syn-1").status_code == 200
        assert read.call_args.args[-1] == "SYN-1"
        assert client.get("/api/v1/serials/a%20b").status_code == 422
    assert client.get("/api/v1/lots").status_code == 422


def test_published_contract_describes_every_stock_route() -> None:
    document = json.loads(Path("contracts/openapi.json").read_text(encoding="utf-8"))
    assert document["x-contract-versions"]["stock"] == "1.1.0"
    published = {
        (method, path)
        for path, item in document["paths"].items()
        for method, operation in item.items()
        if "stock" in operation.get("tags", [])
    }
    assert published == {
        ("post", "/api/v1/sessions/{session_id}/uses"),
        ("post", "/api/v1/sessions/{session_id}/replacements"),
        ("get", "/api/v1/sessions/{session_id}/use"),
        ("get", "/api/v1/serials/{serial}"),
        ("get", "/api/v1/lots"),
        ("get", "/api/v1/kits"),
    }
    for method, path in published:
        responses = document["paths"][path][method]["responses"]
        assert {"401", "403", "404", "409", "422", "503"} <= responses.keys()
