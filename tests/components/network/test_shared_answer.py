"""The route gives a kept answer as it is, and still asks who is reading."""

from datetime import date
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.identity.access import Access, Binding, FixedRoles
from app.network import prepared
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


def test_an_answer_without_a_lost_centre_is_not_kept_for_those_who_have_it() -> None:
    """The right to one centre can end between the two questions of one request."""
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    both = [SimpleNamespace(site_id=n, entity_id=None) for n in (1, 2)]
    asked = iter([both, both[:1], both, both])

    def places(*_: Any, bodies: bool) -> tuple[Any, list[Any]]:
        return SimpleNamespace(today=date(2026, 12, 29)), next(asked)

    def combined(_: Any, clock: Any, rows: list[Any]) -> Any:
        return SimpleNamespace(model_dump_json=lambda: str(len(rows)))

    with (
        patch.object(prepared, "_places", places),
        patch.object(prepared, "_combined", combined),
    ):
        shared = Shared()
        assert shared.read(access, "one", BINDING, "care") == b"1"
        assert shared.read(access, "two", BINDING, "care") == b"2"
