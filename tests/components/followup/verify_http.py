"""Follow lost sessions over real HTTP. The manager opens, the care team resolves."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine

A, B, SITE, X = (str(UUID(int=i)) for i in (1, 2, 3, 5))
FIRST = {"operator_id": A, "site_id": SITE, "entity_id": X}
AVERY = "6eab261a-6fc6-4779-bd00-000000000001"
LISTED = "/api/v1/follow-ups"


def exercise(
    _: Engine, client: httpx.Client, login: Callable[[httpx.Client, str], str]
) -> None:
    now = datetime.now(UTC)
    due = (now + timedelta(hours=8)).isoformat()

    def choose(name: str, context: dict[str, str]) -> None:
        client.headers["x-csrf-token"] = login(client, name)
        chosen = client.post("/api/v1/me/context", json=context)
        assert chosen.status_code == 200
        client.headers["x-csrf-token"] = chosen.json()["csrf"]

    def send(path: str, body: dict[str, Any], key: str | None = None) -> httpx.Response:
        headers = {"Idempotency-Key": key or str(uuid4())}
        return client.post("/api/v1/" + path, json=body, headers=headers)

    assert client.get(LISTED).status_code == 401
    choose("blair", FIRST)
    actions = client.get("/api/v1/me").json()["actions"]
    assert actions["followup.record"] and not actions["followup.resolve"]
    # Earlier journeys lost sessions, and nobody follows them.
    listed = client.get(LISTED)
    assert listed.headers["cache-control"] == "no-store"
    lost = listed.json()["unassigned"][0]
    owned = {"session_id": lost["session_id"], "owner_id": AVERY, "due_at": due}
    body = {
        "opened_at": now.isoformat(),
        "reason": "loop_down",
        "sessions": [{**owned, "action": "rebook"}],
    }
    alone = {"session_id": lost["session_id"], "action": "rebook"}
    assert send("incidents", {**body, "sessions": [alone]}).status_code == 422
    key = str(uuid4())
    opened = send("incidents", body, key)
    assert opened.status_code == 201, opened.text
    again = send("incidents", body, key)
    assert (again.status_code, again.json()) == (200, opened.json())
    twice = send("incidents", body)
    assert (twice.status_code, twice.json()["code"]) == (409, "already_followed")
    incident = opened.json()["incident"]
    (follow_up,) = incident["follow_ups"]
    assert follow_up["session"] == lost
    target = f"follow-ups/{follow_up['follow_up_id']}"
    step: dict[str, Any] = {"owner_id": AVERY, "due_at": due, "action": "rebook"}
    step |= {"planned_at": now.isoformat(), "previous_revision": 1}
    later = {"proposal": {"service_date": "2099-01-01"}}
    planned = send(target + "/plan", {**step, **later})
    assert planned.status_code == 201, planned.text
    assert planned.json()["follow_up"]["state"] == "proposed"
    stale = send(target + "/plan", step)
    assert (stale.status_code, stale.json()["code"]) == (409, "stale_revision")
    end = {
        "resolved_at": now.isoformat(),
        "previous_revision": 2,
        "resolution": "done",
        "reason": "seen_by_doctor",
    }
    assert send(target + "/resolve", end).status_code == 403

    choose("avery", FIRST)
    rebooked = send(target + "/resolve", {**end, "resolution": "rebooked"})
    assert (rebooked.status_code, rebooked.json()["code"]) == (409, "wrong_replacement")
    resolved = send(target + "/resolve", end)
    assert resolved.status_code == 201, resolved.text
    kept = client.get(f"/api/v1/incidents/{incident['incident_id']}").json()
    assert kept["follow_ups"][0]["session"] == lost
    assert [s["state"] for s in kept["follow_ups"][0]["history"]] == [
        "open",
        "proposed",
        "done",
    ]
    choose("blair", {**FIRST, "operator_id": B})
    foreign = client.get(f"/api/v1/incidents/{incident['incident_id']}")
    assert foreign.status_code == 404
    assert client.get(LISTED).json()["follow_ups"] == []
    print("Verified follow-ups over HTTP.")
