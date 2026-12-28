"""The route gives a kept answer as it is, and still asks who is reading."""

from typing import Any
from unittest.mock import patch

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.identity.access import Access, Binding, FixedRoles
from app.network.prepared import Shared
from app.network.routes import network_router
from tools.ci.services.identity import PRIMARY

BINDING = Binding(subject="synthetic", role="headoffice", scope=PRIMARY)


def test_a_prepared_page_is_the_kept_answer_and_never_stored() -> None:
    calls: list[str] = []

    def reader(_: Request) -> tuple[str, Binding]:
        calls.append("read")
        return "synthetic", BINDING

    app = FastAPI()
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    app.include_router(network_router(access, reader, "prepared"))
    asked: list[Any] = []

    def kept(self: Shared, *given: Any) -> bytes:
        asked.append(given)
        return b'{"kept":true}'

    with patch.object(Shared, "read", kept):
        answer = TestClient(app).get("/api/v1/network/care")
    assert (answer.status_code, answer.json()) == (200, {"kept": True})
    assert answer.headers["content-type"] == "application/json"
    assert answer.headers["cache-control"] == "no-store"
    assert asked == [(access, "synthetic", BINDING, "care")]
    # Once before the work and once after it.
    assert calls == ["read"] * 2
