"""Run, read and drill into a weekly metric over real HTTP as a manager.

Loaded after the billing journey, on a restarted server and the same database.
"""

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine

A, B, SITE, X = (str(UUID(int=i)) for i in (1, 2, 3, 5))
FIRST = {"operator_id": A, "site_id": SITE, "entity_id": X}
SECOND = {**FIRST, "operator_id": B}


def exercise(
    admin: Engine, client: httpx.Client, login: Callable[[httpx.Client, str], str]
) -> None:
    def choose(name: str, context: dict[str, str]) -> None:
        client.headers["x-csrf-token"] = login(client, name)
        chosen = client.post("/api/v1/me/context", json=context)
        assert chosen.status_code == 200
        client.headers["x-csrf-token"] = chosen.json()["csrf"]

    def compute(week: str, key: str, at: str) -> httpx.Response:
        return client.post(
            "/api/v1/metrics/runs",
            json={"occurred_at": at, "week_start": week},
            headers={"Idempotency-Key": key},
        )

    with admin.connect() as conn:
        today: date = conn.exec_driver_sql(
            "SELECT timezone(timezone, now())::date FROM site WHERE operator_id=%s AND id=%s",
            (A, SITE),
        ).scalar_one()
    week = (today - timedelta(days=today.weekday())).isoformat()
    at, key = datetime.now(UTC).isoformat(), str(uuid4())

    choose("avery", FIRST)
    assert compute(week, key, at).status_code == 403
    assert client.get(f"/api/v1/metrics/weeks/{week}").status_code == 403

    choose("blair", FIRST)
    actions = client.get("/api/v1/me").json()["actions"]
    assert actions["metrics.run"] and actions["metrics.read"]
    assert not actions["session.start"] and not actions["finance.review.read"]
    assert client.get("/api/v1/billing/reviews").status_code == 403

    done = compute(week, key, at)
    assert done.status_code == 201, done.text
    run: dict[str, Any] = done.json()["run"]
    values = {v["metric"]: v for v in run["values"]}
    coverage = values["verified_coverage"]
    # The scan journey left at least one delivered session with a barcode.
    assert 1 <= coverage["numerator"] <= coverage["denominator"]
    assert sum(v["numerator"] for v in run["values"]) == coverage["denominator"]
    assert run["definition_version"] == 1 and run["week_complete"] is False
    assert run["sources"]["uses"] <= run["cutoff"]
    again = compute(week, key, at)
    assert again.status_code == 200 and again.json() == done.json()
    assert client.get(f"/api/v1/metrics/weeks/{week}").json() == run

    path = f"/api/v1/metrics/runs/{run['run_id']}"
    assert client.get(path).json() == run
    drill = client.get(
        path + "/sessions", params={"metric": "verified_coverage", "counted": True}
    )
    sessions = drill.json()["sessions"]
    assert len(sessions) == coverage["numerator"]
    assert all(set(s["captures"]) == {"barcode"} for s in sessions)
    assert "patient" not in drill.text

    not_monday = (date.fromisoformat(week) + timedelta(days=1)).isoformat()
    assert compute(not_monday, str(uuid4()), at).status_code == 422
    empty = compute("2001-01-01", str(uuid4()), at).json()["run"]["values"][0]
    assert (empty["numerator"], empty["unknown_reason"]) == (None, "no_roster")
    missing = client.get("/api/v1/metrics/weeks/2001-01-08")
    assert (missing.status_code, missing.json()["code"]) == (404, "not_computed")

    choose("blair", SECOND)
    assert client.get(path).status_code == 403
    print("Verified weekly metrics, drill-down, replay and role denial over HTTP.")
