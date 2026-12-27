"""Record a count with a lost reply and read its cases over real HTTP.

Loaded after the serial use HTTP journey, on the same server and database.
"""

from collections.abc import Callable
from datetime import UTC, datetime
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

    def send(body: dict[str, Any], key: str) -> httpx.Response:
        return client.post(
            "/api/v1/counts", json=body, headers={"Idempotency-Key": key}
        )

    def open_cases() -> int:
        answer = client.get("/api/v1/variance-cases")
        assert answer.status_code == 200, answer.text
        return int(answer.json()["open_cases"])

    def of_lot(lot_id: str) -> set[str]:
        """The open cases of one lot. The list is complete on its first page here."""
        answer = client.get("/api/v1/variance-cases", params={"limit": 200}).json()
        assert answer["next_cursor"] is None
        return {c["case_id"] for c in answer["cases"] if c["lot_id"] == lot_id}

    assert client.get("/api/v1/variance-cases").status_code == 401
    choose("avery", FIRST)
    (lot,) = client.get("/api/v1/lots", params={"code": "COUNT-big"}).json()["lots"]
    with admin.connect() as conn:
        balance: int = conn.exec_driver_sql(
            "SELECT sum(qty_signed)::int FROM stock_movement WHERE lot_id=%s",
            (lot["lot_id"],),
        ).scalar_one()
    before, older = open_cases(), of_lot(lot["lot_id"])
    assert len(older) == 1
    key = str(uuid4())
    body = {
        "counted_at": datetime.now(UTC).isoformat(),
        "lines": [
            {
                "item_id": lot["item_id"],
                "lot_id": lot["lot_id"],
                "observed": str(balance - 4),
                "unit_cost": {"minor": 60_000, "currency": "INR"},
            }
        ],
    }
    saved = send(body, key)
    assert saved.status_code == 201, saved.text
    # The earlier case for this item has no confirmed cause.
    (line,) = saved.json()["count"]["lines"]
    assert (line["delta"], line["exposure_minor"]) == ("-4", "240000")
    repeated = send(body, key)
    assert repeated.status_code == 200 and repeated.json() == saved.json()
    # The newer count of the lot takes the place of the case of the older one.
    assert of_lot(lot["lot_id"]) == {line["case_id"]} != older
    assert open_cases() == before
    count = saved.json()["count"]
    assert client.get(f"/api/v1/counts/{key}").json() == count
    found: list[dict[str, Any]] = client.get(
        "/api/v1/variance-cases", params={"limit": 200}
    ).json()["cases"]
    (case,) = [c for c in found if c["case_id"] == line["case_id"]]
    assert case["reasons"] == ["unexplained_repeat", "value"]
    changed = {**body, "lines": [{**body["lines"][0], "observed": "1"}]}  # type: ignore[dict-item]
    assert send(changed, key).json()["code"] == "command_conflict"
    future = {**body, "counted_at": "2099-01-01T00:00:00Z"}
    assert send(future, str(uuid4())).json()["code"] == "time_in_future"

    choose("blair", SECOND)
    assert open_cases() == 0
    assert client.get(f"/api/v1/counts/{key}").status_code == 404
    assert send(body, str(uuid4())).json()["code"] == "unknown_lot"
    print("Verified a stock count, its case and denied scopes over HTTP.")
