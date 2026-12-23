"""Enter one expense over real HTTP as billing staff, who cannot approve it."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine

A, B, SITE, X = (str(UUID(int=i)) for i in (1, 2, 3, 5))
FIRST = {"operator_id": A, "site_id": SITE, "entity_id": X}
LISTED = "/api/v1/expenses"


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
        return client.post(LISTED + path, json=body, headers=headers)

    bill = {
        "requested_at": now,
        "source_ref": "HTTP-WO-1",
        "category": "maintenance",
        "amount_minor": 45_000,
        "currency": "INR",
        "evidence_ref": "bill/1",
    }
    # The nurse sees no amounts.
    choose("avery", FIRST)
    assert client.get(LISTED).status_code == 403
    assert send("", bill).status_code == 403

    choose("blair", FIRST)
    actions = client.get("/api/v1/me").json()["actions"]
    assert actions["finance.expense.request"] and not actions["finance.expense.decide"]
    key = str(uuid4())
    entered = send("", bill, key)
    assert entered.status_code == 201, entered.text
    expense = entered.json()["expense"]
    assert (expense["state"], expense["export"]) == ("open", None)
    again = send("", bill, key)
    assert (again.status_code, again.json()) == (200, entered.json())
    changed = send("", {**bill, "amount_minor": 1}, key)
    assert (changed.status_code, changed.json()["code"]) == (409, "command_conflict")
    for change, status, code in (
        ({}, 409, "duplicate_source"),
        ({"source_ref": "HTTP-WO-2", "amount_minor": 500_001}, 422, "over_limit"),
        ({"source_ref": "HTTP-WO-2", "currency": "USD"}, 422, "currency_mismatch"),
        ({"category": "travel"}, 422, "invalid_request"),
    ):
        answer = send("", {**bill, **change})
        assert (answer.status_code, answer.json()["code"]) == (status, code)
    target = "/" + expense["expense_id"]
    undo = {"requested_at": now, "reason": "wrong_site", "evidence_ref": "bill/2"}
    early = send(target + "/reversals", undo)
    assert (early.status_code, early.json()["code"]) == (409, "not_reversible")
    lost = send(f"/{uuid4()}/reversals", undo)
    assert (lost.status_code, lost.json()["code"]) == (404, "not_found")
    decision = {
        "decided_at": now,
        "verdict": "approve",
        "reason": "checked",
        "proof_id": str(uuid4()),
    }
    assert send(target + "/decision", decision).status_code == 403
    listed = client.get(LISTED)
    assert listed.headers["cache-control"] == "no-store"
    assert expense in listed.json()["expenses"]
    print("Verified expense requests over HTTP.")
