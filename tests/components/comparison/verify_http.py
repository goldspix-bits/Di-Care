"""Import, correct and review an invoice over real HTTP as billing staff.

Loaded after the stock count HTTP journey, on the same server and database.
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

    def send(path: str, body: dict[str, Any], key: str) -> httpx.Response:
        headers = {"Idempotency-Key": key}
        return client.post("/api/v1/billing/" + path, json=body, headers=headers)

    def now() -> str:
        return datetime.now(UTC).isoformat()

    # SCAN-1 used a first dialyzer in the scan journey. End it as the nurse.
    choose("avery", FIRST)
    assert client.get("/api/v1/billing/reviews").status_code == 403
    roster = client.get("/api/v1/rosters", params={"service_date": "2026-04-06"})
    (session,) = [
        s for s in roster.json()["sessions"] if s["source_booking_id"] == "SCAN-1"
    ]
    path = f"/api/v1/sessions/{session['session_id']}"
    ended = client.post(
        path + "/finish",
        json={"occurred_at": now(), "outcome": "completed"},
        headers={"Idempotency-Key": str(uuid4()), "If-Match": str(session["version"])},
    )
    assert ended.status_code == 201, ended.text
    assert ended.json()["session"]["disposition"]["ownership"] == "FIRST"

    # The same person who works at another operator holds only billing here.
    choose("blair", FIRST)
    assert client.get(path).status_code == 403
    actions = client.get("/api/v1/me").json()["actions"]
    assert actions["finance.review.read"] and not actions["session.start"]
    day = {"occurred_at": now(), "service_date": "2026-04-06"}
    compared = send("comparisons", day, str(uuid4()))
    assert compared.status_code == 201 and compared.json()["sessions"] >= 1
    review = f"/api/v1/billing/reviews/{session['session_id']}"
    waiting = client.get(review).json()["review"]
    assert (waiting["state"], waiting["invoice"]) == ("pending", None)
    assert (waiting["expected_code"], waiting["expected_amount_minor"]) == (
        "HD-FIRST",
        250_000,
    )
    assert "patient_ref" not in waiting and "patient_id" not in waiting

    line = {
        "source": "ledger",
        "line_ref": "INV-SCAN-1",
        "revision": 1,
        "source_booking_id": "SCAN-1",
        "service_date": waiting["delivered_on"],
        "code": "HD-FIRST",
        "amount_minor": 260_000,
        "currency": "INR",
        "ownership": "FIRST",
    }
    key, body = str(uuid4()), {"occurred_at": now(), "lines": [line]}
    wrong = send("invoices", body, key)
    assert wrong.status_code == 201, wrong.text
    (found,) = wrong.json()["reviews"]
    assert (found["state"], found["reasons"]) == ("mismatch", ["invoice_amount"])
    repeated = send("invoices", body, key)
    assert repeated.status_code == 200 and repeated.json() == wrong.json()
    changed = {"occurred_at": now(), "lines": [{**line, "amount_minor": 1}]}
    conflict = send("invoices", changed, str(uuid4()))
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "revision_conflict"
    fixed = {**line, "revision": 2, "amount_minor": 250_000}
    corrected = send("invoices", {"occurred_at": now(), "lines": [fixed]}, str(uuid4()))
    assert corrected.json()["reviews"][0]["state"] == "matched"
    detail = client.get(review).json()
    assert [i["amount_minor"] for i in detail["invoices"]] == [260_000, 250_000]
    assert [h["state"] for h in detail["history"]] == ["pending", "mismatch", "matched"]
    listed = client.get("/api/v1/billing/reviews", params={"state": "matched"}).json()
    assert session["session_id"] in {r["session_id"] for r in listed["reviews"]}

    choose("blair", SECOND)
    assert client.get(review).status_code == 403
    with admin.connect() as conn:
        assert (
            conn.exec_driver_sql(
                """SELECT count(*) FROM stock_movement m JOIN invoice_fact f
                   ON f.event_id=m.event_id"""
            ).scalar_one()
            == 0
        )
    print("Verified invoice import, correction, review and role denial over HTTP.")
