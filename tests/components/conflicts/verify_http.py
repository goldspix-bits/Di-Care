"""Report two uses of one dialyzer over real HTTP, on the database proof's roster."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine

A, B, SITE, X = (str(UUID(int=i)) for i in (1, 2, 3, 5))
LOOP, STATION, RECIPE, TUBING = (
    str(UUID(int=i)) for i in (80_001, 80_002, 80_003, 80_021)
)
FIRST = {"operator_id": A, "site_id": SITE, "entity_id": X}


def exercise(
    _: Engine, client: httpx.Client, login: Callable[[httpx.Client, str], str]
) -> None:
    def now() -> str:
        return datetime.now(UTC).isoformat()

    def choose(name: str, context: dict[str, str]) -> None:
        client.headers["x-csrf-token"] = login(client, name)
        chosen = client.post("/api/v1/me/context", json=context)
        assert chosen.status_code == 200
        client.headers["x-csrf-token"] = chosen.json()["csrf"]

    def send(path: str, body: dict[str, Any], key: str) -> httpx.Response:
        headers = {"Idempotency-Key": key, "If-Match": '"1"'}
        return client.post("/api/v1/" + path, json=body, headers=headers)

    def report() -> dict[str, Any]:
        line = {"line_id": str(uuid4()), "lot_id": TUBING, "quantity": "1"}
        return {
            "occurred_at": now(),
            "serial": "claim-8",
            "serial_version": 0,
            "capture": "barcode",
            "kit": {"recipe_id": RECIPE, "components": [line]},
        }

    nobody = f"sessions/{uuid4()}/claims"
    assert send(nobody, report(), str(uuid4())).status_code == 401
    choose("avery", FIRST)
    page = client.get("/api/v1/rosters", params={"service_date": "2026-08-03"})
    ids = {s["source_booking_id"]: s["session_id"] for s in page.json()["sessions"]}
    one, two = ids["Q7"], ids["Q9"]
    for session in (one, two):
        started = send(
            f"sessions/{session}/start",
            {
                "occurred_at": now(),
                "station_id": STATION,
                "loop_id": LOOP,
                "loop_version": 1,
                "patient_confirmed": True,
            },
            str(uuid4()),
        )
        assert started.status_code == 201, started.text
    first = send(f"sessions/{one}/claims", report(), str(uuid4()))
    assert (first.status_code, first.json()["decision"]) == (201, "accepted"), (
        first.text
    )
    late, key = report(), str(uuid4())
    second = send(f"sessions/{two}/claims", late, key)
    assert (second.status_code, second.json()["decision"]) == (201, "contested")
    again = send(f"sessions/{two}/claims", late, key)
    assert (again.status_code, again.json()) == (200, second.json())
    changed = send(f"sessions/{two}/claims", report(), key)
    assert (changed.status_code, changed.json()["code"]) == (409, "command_conflict")
    listed = client.get("/api/v1/disputes").json()["disputes"]
    (found,) = [d for d in listed if d["serial"] == "CLAIM-8"]
    assert found["dispute_id"] == second.json()["dispute_id"]
    assert [c["session_id"] for c in found["claims"]] == [one, two]
    assert client.get("/api/v1/serials/claim-8").json()["state"] == "HELD"
    choose("blair", {**FIRST, "operator_id": B})
    assert client.get("/api/v1/disputes").json() == {"disputes": []}
    assert send(f"sessions/{two}/claims", report(), str(uuid4())).status_code == 404
    print("Verified competing claims and their dispute over HTTP.")
