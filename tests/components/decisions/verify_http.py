"""Ask for a correction over real HTTP. The person who asks cannot decide."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine

A, B, SITE, X = (str(UUID(int=i)) for i in (1, 2, 3, 5))
FIRST = {"operator_id": A, "site_id": SITE, "entity_id": X}
LISTED = "/api/v1/stock-adjustments"


def exercise(
    _: Engine, client: httpx.Client, login: Callable[[httpx.Client, str], str]
) -> None:
    now = datetime.now(UTC).isoformat()

    def choose(name: str, context: dict[str, str]) -> None:
        client.headers["x-csrf-token"] = login(client, name)
        chosen = client.post("/api/v1/me/context", json=context)
        assert chosen.status_code == 200
        client.headers["x-csrf-token"] = chosen.json()["csrf"]

    def send(path: str, body: dict[str, Any], key: str | None = None) -> httpx.Response:
        headers = {"Idempotency-Key": key or str(uuid4())}
        return client.post("/api/v1/" + path, json=body, headers=headers)

    assert client.get(LISTED).status_code == 401
    choose("avery", FIRST)
    (lot,) = client.get("/api/v1/lots", params={"code": "DECIDE-2"}).json()["lots"]
    line = {"item_id": lot["item_id"], "lot_id": lot["lot_id"], "observed": "137"}
    line["unit_cost"] = {"minor": 100, "currency": "INR"}
    counted = send(
        "counts", {"counted_at": datetime.now(UTC).isoformat(), "lines": [line]}
    )
    assert counted.status_code == 201, counted.text
    case = counted.json()["count"]["lines"][0]["case_id"]
    ask = {"requested_at": now, "cause": "breakage", "evidence_ref": "form/21"}
    key = str(uuid4())
    asked = send(f"variance-cases/{case}/adjustments", ask, key)
    assert asked.status_code == 201, asked.text
    adjustment = asked.json()["adjustment"]
    assert (adjustment["delta"], adjustment["state"]) == ("-2", "open")
    again = send(f"variance-cases/{case}/adjustments", ask, key)
    assert (again.status_code, again.json()) == (200, asked.json())
    twice = send(f"variance-cases/{case}/adjustments", ask)
    assert (twice.status_code, twice.json()["code"]) == (409, "already_requested")
    lost = send(f"variance-cases/{uuid4()}/adjustments", ask)
    assert (lost.status_code, lost.json()["code"]) == (404, "not_found")
    target = f"stock-adjustments/{adjustment['adjustment_id']}"
    early = send(target + "/reversals", ask)
    assert early.status_code == 409, early.text
    decision = {
        "decided_at": now,
        "verdict": "approve",
        "reason": "checked",
        "proof_id": str(uuid4()),
    }
    assert send(target + "/decision", decision).status_code == 403
    listed = client.get(LISTED, params={"case_id": case})
    assert listed.headers["cache-control"] == "no-store"
    assert listed.json()["adjustments"] == [adjustment]
    # Under another operator, neither the lists nor a known number shows it.
    choose("blair", {**FIRST, "operator_id": B})
    for path in ("", "/reversible", f"?case_id={case}"):
        assert client.get(LISTED + path).json() == {"adjustments": []}, path
    print("Verified stock adjustment requests over HTTP.")
