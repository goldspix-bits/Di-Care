"""Reserve, hold and move stock over real HTTP, on what the database proof left."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine

A, B, SITE, X, LOT = (str(UUID(int=i)) for i in (1, 2, 3, 5, 71_005))
FIRST = {"operator_id": A, "site_id": SITE, "entity_id": X}


def exercise(
    _: Engine, client: httpx.Client, login: Callable[[httpx.Client, str], str]
) -> None:
    now = datetime.now(UTC)

    def choose(name: str, context: dict[str, str]) -> None:
        client.headers["x-csrf-token"] = login(client, name)
        chosen = client.post("/api/v1/me/context", json=context)
        assert chosen.status_code == 200
        client.headers["x-csrf-token"] = chosen.json()["csrf"]

    def send(path: str, body: dict[str, Any], key: str | None = None) -> httpx.Response:
        return client.post(
            f"/api/v1/{path}",
            json=body,
            headers={"Idempotency-Key": key or str(uuid4())},
        )

    def lot() -> dict[str, Any]:
        answer = client.get("/api/v1/availability")
        assert answer.status_code == 200, answer.text
        assert answer.headers["cache-control"] == "no-store"
        lots = (lot for item in answer.json()["items"] for lot in item["lots"])
        return next(lot for lot in lots if lot["lot_id"] == LOT)

    def wish(quantity: str) -> dict[str, Any]:
        return {
            "reserved_at": now.isoformat(),
            "lot_id": LOT,
            "quantity": quantity,
            "source_ref": str(uuid4()),
            "expires_at": (now + timedelta(hours=1)).isoformat(),
        }

    assert send("reservations", wish("1")).status_code == 401
    choose("avery", FIRST)
    assert (lot()["status"], lot()["usable"]) == ("usable", "10")
    wanted, key = wish("4"), str(uuid4())
    saved = send("reservations", wanted, key)
    assert (saved.status_code, saved.json()["id"]) == (201, key), saved.text
    again = send("reservations", wanted, key)
    assert (again.status_code, again.json()) == (200, saved.json())
    assert (lot()["reserved"], lot()["usable"]) == ("4", "6")
    refusal = send("reservations", wish("7"))
    assert (refusal.status_code, refusal.json()["code"]) == (409, "insufficient_stock")
    held = send(f"lots/{LOT}/holds", {"held_at": now.isoformat(), "reason": "recall"})
    assert held.status_code == 201, held.text
    assert (lot()["status"], lot()["usable"]) == ("held", "0")
    lifted = send(
        f"stock-holds/{held.json()['id']}/lift", {"lifted_at": now.isoformat()}
    )
    assert lifted.status_code == 201, lifted.text
    cancelled = send(f"reservations/{key}/cancel", {"cancelled_at": now.isoformat()})
    assert cancelled.status_code == 201 and lot()["usable"] == "10"
    moved = send(
        "transfers",
        {
            "sent_at": now.isoformat(),
            "lot_id": LOT,
            "quantity": "2",
            "to_site_id": SITE,
            "to_entity_id": None,
        },
    )
    assert moved.status_code == 201, moved.text
    on_the_way = client.get("/api/v1/transfers").json()["transfers"]
    assert moved.json()["id"] in {t["transfer_id"] for t in on_the_way}
    assert lot()["on_hand"] == "8"
    # Another operator sees none of it.
    choose("blair", {**FIRST, "operator_id": B})
    items = client.get("/api/v1/availability").json()["items"]
    assert LOT not in {lot["lot_id"] for item in items for lot in item["lots"]}
    assert client.get("/api/v1/transfers").json()["transfers"] == []
    print("Verified usable stock, reservations, holds and transfers over HTTP.")
