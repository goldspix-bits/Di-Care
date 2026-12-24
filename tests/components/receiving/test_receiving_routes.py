from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.identity.access import _ROLES, Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.contracts import CommandReceipt
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused
from app.stock.receiving.contracts import ItemList, ReceiptList, ReceivingResult
from app.stock.receiving.routes import receiving_router
from app.stock.receiving.service import Done

KEY, ITEM, UNIT = (str(UUID(int=i)) for i in (50, 60, 70))
AT = "2026-03-30T12:00:00Z"
BINDING = Binding(
    subject="synthetic",
    role="warehouse",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
ADD = {"added_at": AT, "code": "DIALYZER", "base_unit": "each"}
LINE: dict[str, Any] = {
    "item_id": ITEM,
    "conversion_id": UNIT,
    "quantity": "2",
    "lot_code": "L1",
    "expiry": None,
}
RECEIVE = {"received_at": AT, "source": "A", "external_ref": "1", "lines": [LINE]}
POSTS: dict[str, tuple[str, dict[str, Any]]] = {
    "add_item": ("stock-items", ADD),
    "receive_goods": ("goods-receipts", RECEIVE),
}
SERVICE = "app.stock.receiving.routes.service."
RESULT = ReceivingResult(
    receipt=CommandReceipt(
        event_id=UUID(KEY), accepted_at=datetime(2026, 3, 30, tzinfo=UTC)
    ),
    id=UUID(KEY),
)


def client(calls: list[str]) -> TestClient:
    def reader(request: Request) -> tuple[str, Binding]:
        calls.append("read")
        return "synthetic", BINDING

    def writer(request: Request) -> tuple[str, Binding]:
        calls.append("write")
        return "synthetic", BINDING

    app = FastAPI()
    app.add_exception_handler(Refused, refused)
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    app.include_router(receiving_router(access, reader, writer))
    return TestClient(app)


@pytest.mark.parametrize("name", POSTS)
def test_commands_use_the_key_and_check_the_login_twice(name: str) -> None:
    path, body = POSTS[name]
    calls: list[str] = []
    for created, status in ((True, 201), (False, 200)):
        with patch(SERVICE + name, return_value=Done(RESULT, created)) as run:
            answer = client(calls).post(
                f"/api/v1/{path}", json=body, headers={"Idempotency-Key": KEY}
            )
        assert (answer.status_code, answer.json()["id"]) == (status, KEY)
        assert run.call_args.args[1:4] == ("synthetic", BINDING, UUID(KEY))
    assert calls == ["write"] * 4
    with patch(SERVICE + name) as run:
        assert client([]).post(f"/api/v1/{path}", json=body).status_code >= 400
    run.assert_not_called()


@pytest.mark.parametrize(
    ("name", "change"),
    [
        ("add_item", {"code": " "}),
        ("add_item", {"packs": [{"name": "each", "factor": "2"}]}),
        ("add_item", {"packs": [{"name": "box", "factor": "0"}]}),
        ("receive_goods", {"lines": []}),
        ("receive_goods", {"external_ref": ""}),
        ("receive_goods", {"received_at": "2026-03-30T12:00:00"}),
        ("receive_goods", {"lines": [{**LINE, "quantity": "0"}]}),
        ("receive_goods", {"lines": [{**LINE, "expiry": "soon"}]}),
        ("receive_goods", {"lines": [{**LINE, "serials": ["A", "a "]}]}),
        ("receive_goods", {"lines": [{**LINE, "serials": ["A"]}] * 2}),
        ("receive_goods", {"lines": [{**LINE, "max_uses": 5}]}),
    ],
)
def test_invalid_commands_are_refused(name: str, change: dict[str, Any]) -> None:
    path, body = POSTS[name]
    with patch(SERVICE + name) as run:
        answer = client([]).post(
            f"/api/v1/{path}",
            json={**body, **change},
            headers={"Idempotency-Key": KEY},
        )
    assert answer.status_code == 422
    run.assert_not_called()


def test_items_and_deliveries_are_read() -> None:
    calls: list[str] = []
    with patch(SERVICE + "read_items", return_value=ItemList(items=())):
        assert client(calls).get("/api/v1/stock-items").json() == {"items": []}
    empty = ReceiptList(receipts=(), more=False)
    with patch(SERVICE + "read_receipts", return_value=empty):
        answer = client(calls).get("/api/v1/goods-receipts")
    assert answer.json() == {"receipts": [], "more": False}
    assert calls == ["read"] * 4


def test_only_the_warehouse_receives_and_labels() -> None:
    for action in ("stock.receive", "stock.item.add", "stock.receipt.read"):
        assert [role for role, held in _ROLES.items() if action in held] == [
            "warehouse"
        ]
    # It neither counts nor uses what it brought in.
    assert not _ROLES["warehouse"] & {"stock.count", "session.record_use"}
