"""Hand over a shift without a roster over real HTTP."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine

A, B, SITE, X = (str(UUID(int=i)) for i in (1, 2, 3, 5))
HERE = {"operator_id": A, "site_id": SITE, "entity_id": X}
AVERY = "6eab261a-6fc6-4779-bd00-000000000001"
SHIFT = "/api/v1/shifts/2026-09-08/NIGHT"


def exercise(
    _: Engine, client: httpx.Client, login: Callable[[httpx.Client, str], str]
) -> None:
    now = datetime.now(UTC)

    def choose(name: str, context: dict[str, Any]) -> None:
        client.headers["x-csrf-token"] = login(client, name)
        chosen = client.post("/api/v1/me/context", json=context)
        assert chosen.status_code == 200
        client.headers["x-csrf-token"] = chosen.json()["csrf"]

    def send(path: str, body: dict[str, Any], key: str | None = None) -> httpx.Response:
        headers = {"Idempotency-Key": key or str(uuid4())}
        return client.post(path, json=body, headers=headers)

    def task(kind: str, reason: str) -> dict[str, Any]:
        due = (now + timedelta(hours=4)).isoformat()
        return {"kind": kind, "reason": reason, "owner_id": AVERY, "due_at": due}

    assert client.get(SHIFT + "/readiness").status_code == 401
    choose("avery", HERE)
    seen = client.get(SHIFT + "/readiness")
    assert seen.status_code == 200, seen.text
    assert seen.headers["cache-control"] == "no-store"
    shift = seen.json()
    # Nobody imported a roster or counted the staff, so nobody knows.
    assert (shift["bookings"], shift["revision"]) == (None, 0)
    assert {"roster_missing", "staff_unknown"} <= set(shift["gaps"])
    assert {shift[part]["status"] for part in ("stations", "kits", "staff")} == {
        "unknown"
    }
    check = {
        "checked_at": now.isoformat(),
        "previous_revision": 0,
        "recipe_id": None,
        "staff": None,
        "tasks": [],
    }
    alone = send(SHIFT + "/checks", check)
    assert (alone.status_code, alone.json()["code"]) == (422, "owner_required")
    check["tasks"] = [
        *(task("gap", gap) for gap in shift["gaps"]),
        task("clinical", "missed_last_visit"),
    ]
    key = str(uuid4())
    saved = send(SHIFT + "/checks", check, key)
    assert saved.status_code == 201, saved.text
    again = send(SHIFT + "/checks", check, key)
    assert (again.status_code, again.json()["receipt"]) == (
        200, saved.json()["receipt"],
    )  # fmt: skip
    late = send(SHIFT + "/checks", check)
    assert (late.status_code, late.json()["code"]) == (409, "stale_check")
    tasks = {t["kind"]: t["task_id"] for t in saved.json()["shift"]["tasks"]}
    done = {"closed_at": now.isoformat(), "outcome": "called"}
    stuck = send(f"/api/v1/handover-tasks/{tasks['gap']}/close", done)
    assert (stuck.status_code, stuck.json()["code"]) == (409, "gap_open")
    closed = send(f"/api/v1/handover-tasks/{tasks['clinical']}/close", done)
    assert closed.status_code == 201, closed.text
    left = client.get(SHIFT + "/readiness").json()
    assert (left["revision"], {t["kind"] for t in left["tasks"]}) == (1, {"gap"})
    choose("blair", {**HERE, "operator_id": B})
    assert client.get(SHIFT + "/readiness").json()["tasks"] == []
    print("Verified shift readiness and handover over HTTP.")
