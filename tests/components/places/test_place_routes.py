import base64
from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.places.contracts import Look, PlaceRequest, PlaceView
from app.places.routes import place_router
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused

NOW = datetime(2026, 3, 30, 12, tzinfo=UTC)
BINDING = Binding(
    subject="synthetic",
    role="admin",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
PNG = b"\x89PNG\r\n\x1a\n"
LOOK: dict[str, Any] = {
    "place_name": "North",
    "brand_name": "Synthetic Care",
    "colour": "#123456",
}
ASK: dict[str, Any] = {
    "requested_at": NOW,
    "place_name": "South",
    "entity": "new",
    "entity_code": "E2",
    "reason": "second",
}
SITE = {"code": "SOUTH", "region_code": "R1", "timezone": "Asia/Kolkata"}


def client(calls: list[str]) -> TestClient:
    def caller(request: Request) -> tuple[str, Binding]:
        calls.append(request.method)
        return "synthetic", BINDING

    app = FastAPI()
    app.add_exception_handler(Refused, refused)
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    app.include_router(place_router(access, caller, caller))
    return TestClient(app)


def test_the_login_is_checked_before_and_after_a_read() -> None:
    calls: list[str] = []
    found = PlaceView(revisions=(), requests=())
    with patch("app.places.routes.service.read_place", return_value=found):
        assert client(calls).get("/api/v1/place").status_code == 200
    assert calls == ["GET"] * 2


def test_each_command_needs_its_key() -> None:
    body = {"changed_at": NOW.isoformat(), "base_revision": 0, "look": LOOK}
    with patch("app.places.routes.service.save_settings") as run:
        answer = client([]).post("/api/v1/place/settings", json=body)
    assert answer.status_code == 422
    run.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"colour": "#ffee00"},
        {"colour": "red"},
        {"colour": "#12345g"},
        {"place_name": " "},
        {"brand_name": "x" * 41},
        {"logo": "not base64"},
        {"logo": base64.b64encode(b"<svg onload=x>").decode()},
        {"logo": base64.b64encode(PNG + bytes(100_000)).decode()},
    ],
)
def test_an_unreadable_or_unsafe_look_is_refused(change: dict[str, str]) -> None:
    Look.model_validate({**LOOK, "logo": base64.b64encode(PNG).decode()})
    with pytest.raises(ValidationError):
        Look.model_validate({**LOOK, **change})


@pytest.mark.parametrize(
    "change",
    [
        {"entity": "same", "entity_code": None},
        {"entity": "none", "entity_code": None},
        {"entity_code": None},
        {"site": SITE, "entity": "same"},
        {"site": {**SITE, "code": "with space"}},
        {"site": {**SITE, "region_code": ""}},
    ],
)
def test_a_place_needs_something_new_with_its_code(change: dict[str, Any]) -> None:
    PlaceRequest.model_validate(ASK)
    PlaceRequest.model_validate(
        {**ASK, "site": SITE, "entity": "none", "entity_code": None}
    )
    with pytest.raises(ValidationError):
        PlaceRequest.model_validate({**ASK, **change})
