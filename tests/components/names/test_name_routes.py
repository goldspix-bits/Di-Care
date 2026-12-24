from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.names.contracts import NamedAsset, NamedPerson, Names
from app.names.routes import name_router

BINDING = Binding(
    subject="synthetic",
    role="capture",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
FOUND = Names(
    people=(NamedPerson(person_id=UUID(int=3), name="Nurse Demo", role="capture"),),
    assets=(NamedAsset(asset_id=UUID(int=9), kind="station", name="Bay 1"),),
)


def client(calls: list[str], leaves: bool = False) -> TestClient:
    def caller(request: Request) -> tuple[str, Binding]:
        calls.append(request.method)
        if leaves and len(calls) == 2:
            raise PermissionError
        return "synthetic", BINDING

    app = FastAPI()
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    app.include_router(name_router(access, caller))
    return TestClient(app)


def test_the_login_is_checked_before_and_after_the_read() -> None:
    calls: list[str] = []
    with patch("app.names.routes.service.read_names", return_value=FOUND):
        answer = client(calls).get("/api/v1/names")
        assert answer.status_code == 200
        assert answer.headers["cache-control"] == "no-store"
        assert answer.json()["assets"][0]["name"] == "Bay 1"
        assert calls == ["GET"] * 2
        # Names are not given to somebody whose login ended meanwhile.
        with pytest.raises(PermissionError):
            client([], leaves=True).get("/api/v1/names")
