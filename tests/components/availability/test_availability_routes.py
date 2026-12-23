from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.contracts import CommandReceipt
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused
from app.stock.availability.contracts import Availability, StockResult, TransferList
from app.stock.availability.routes import availability_router
from app.stock.availability.service import Done, _item

KEY, LOT, OTHER = (UUID(int=i) for i in (50, 60, 70))
NOW = datetime(2026, 3, 30, 12, tzinfo=UTC)
AT, LATER = "2026-03-30T12:00:00Z", "2026-03-30T16:00:00Z"
TODAY = date(2026, 3, 30)
BINDING = Binding(
    subject="synthetic",
    role="capture",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
RESERVE = {
    "reserved_at": AT,
    "lot_id": str(LOT),
    "quantity": "2.5",
    "source_ref": str(OTHER),
    "expires_at": LATER,
}
SEND = {
    "sent_at": AT,
    "lot_id": str(LOT),
    "quantity": "1",
    "to_site_id": str(OTHER),
    "to_entity_id": None,
}
RECEIVE = {"received_at": AT, "lot_id": str(LOT), "quantity": "1"}
# Path, body and the service function that does the work.
POSTS: dict[str, tuple[str, dict[str, Any]]] = {
    "reserve": ("reservations", RESERVE),
    "cancel_reservation": (f"reservations/{OTHER}/cancel", {"cancelled_at": AT}),
    "hold_lot": (f"lots/{OTHER}/holds", {"held_at": AT, "reason": "recall"}),
    "lift_hold": (f"stock-holds/{OTHER}/lift", {"lifted_at": AT}),
    "send_transfer": ("transfers", SEND),
    "receive_transfer": (f"transfers/{OTHER}/receive", RECEIVE),
}
SERVICE = "app.stock.availability.routes.service."
RESULT = StockResult(receipt=CommandReceipt(event_id=KEY, accepted_at=NOW), id=KEY)
HEADERS = {"Idempotency-Key": str(KEY)}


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
    app.include_router(availability_router(access, reader, writer))
    return TestClient(app)


@pytest.mark.parametrize("name", POSTS)
def test_commands_use_the_key_and_check_the_login_twice(name: str) -> None:
    path, body = POSTS[name]
    calls: list[str] = []
    for created, status in ((True, 201), (False, 200)):
        with patch(SERVICE + name, return_value=Done(RESULT, created)) as run:
            answer = client(calls).post(f"/api/v1/{path}", json=body, headers=HEADERS)
        assert (answer.status_code, answer.json()["id"]) == (status, str(KEY))
        assert run.call_args.args[1:4] == ("synthetic", BINDING, KEY)
        if str(OTHER) in path:
            assert run.call_args.args[4] == OTHER
    assert calls == ["write"] * 4


@pytest.mark.parametrize("name", POSTS)
def test_commands_need_a_key(name: str) -> None:
    path, body = POSTS[name]
    with patch(SERVICE + name) as run:
        answer = client([]).post(f"/api/v1/{path}", json=body)
    assert answer.status_code >= 400
    run.assert_not_called()


@pytest.mark.parametrize(
    ("name", "change"),
    [
        ("reserve", {"quantity": "0"}),
        ("reserve", {"quantity": "-1"}),
        ("reserve", {"quantity": 1}),
        ("reserve", {"quantity": "0.0000001"}),
        ("reserve", {"expires_at": None}),
        ("reserve", {"expires_at": "2026-03-30T16:00:00"}),
        ("reserve", {"source_ref": None}),
        ("hold_lot", {"reason": "Bad batch"}),
        ("send_transfer", {"quantity": "0"}),
        ("send_transfer", {"to_site_id": None}),
        ("receive_transfer", {"lot_id": None}),
        ("receive_transfer", {"missing": "1"}),
    ],
)
def test_invalid_commands_are_refused(name: str, change: dict[str, Any]) -> None:
    path, body = POSTS[name]
    with patch(SERVICE + name) as run:
        answer = client([]).post(
            f"/api/v1/{path}", json={**body, **change}, headers=HEADERS
        )
    assert answer.status_code == 422
    run.assert_not_called()


def test_stock_is_read_for_a_day_and_never_cached() -> None:
    calls: list[str] = []
    view = Availability(as_of=NOW, day=TODAY, items=())
    with patch(SERVICE + "read_availability", return_value=view) as read:
        answer = client(calls).get("/api/v1/availability?day=2026-03-30")
        assert client([]).get("/api/v1/availability?day=soon").status_code == 422
    assert (answer.status_code, answer.json()["items"]) == (200, [])
    assert answer.headers["cache-control"] == "no-store"
    assert read.call_args.args[1:] == ("synthetic", BINDING, TODAY)
    assert calls == ["read"] * 2


def test_transfers_are_listed() -> None:
    with patch(SERVICE + "read_transfers", return_value=TransferList(transfers=())):
        answer = client([]).get("/api/v1/transfers")
    assert (answer.status_code, answer.json()) == (200, {"transfers": []})


def lot(status: str, usable: str | None, expiry: date | None) -> dict[str, Any]:
    return {
        "item_id": KEY, "code": "KIT", "base_unit": "each", "lot_id": LOT,
        "lot_code": "L1", "expiry": expiry, "status": status,
        "on_hand": Decimal("10.500000"), "reserved": Decimal(0),
        "usable": None if usable is None else Decimal(usable),
    }  # fmt: skip


@pytest.mark.parametrize(
    ("lots", "usable", "known"),
    [
        ([lot("usable", "10.5", date(2027, 1, 1))], "10.5", "10.5"),
        ([lot("usable", "100", date(2026, 3, 30))], "100", "100"),
        # Expired by the day that was asked for.
        ([lot("usable", "10", date(2026, 3, 29))], "0", "0"),
        # One unknown lot makes the total unknown, but not what is known.
        (
            [lot("usable", "10", date(2027, 1, 1)), lot("unknown", None, None)],
            None,
            "10",
        ),
        # An unknown lot that has expired adds nothing for certain.
        (
            [
                lot("usable", "10", date(2027, 1, 1)),
                lot("unknown", None, date(2026, 1, 1)),
            ],
            "10",
            "10",
        ),
        ([lot("held", "0", date(2027, 1, 1))], "0", "0"),
        # An item without a lot is not known to be empty.
        ([{**lot("usable", None, None), "lot_id": None}], None, "0"),
    ],
)
def test_an_item_adds_up_only_what_is_known(
    lots: list[dict[str, Any]], usable: str | None, known: str
) -> None:
    item = _item(list(lots), TODAY)
    assert (item.usable, item.known_usable) == (usable, known)
