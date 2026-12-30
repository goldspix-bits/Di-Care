"""Report contact and a hold over real HTTP, on the restored proof's loop."""

from collections.abc import Callable
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine

A, B, SITE, X, LOOP, OTHER_LOOP, WRITER = (
    str(UUID(int=i)) for i in (1, 2, 3, 5, 15_001, 15_002, 15_010)
)
FIRST = {"operator_id": A, "site_id": SITE, "entity_id": X}
SECOND = {**FIRST, "operator_id": B}
SECRET = "ab" * 32


def exercise(
    admin: Engine, client: httpx.Client, login: Callable[[httpx.Client, str], str]
) -> None:
    def choose(name: str, context: dict[str, str]) -> None:
        client.headers["x-csrf-token"] = login(client, name)
        chosen = client.post("/api/v1/me/context", json=context)
        assert chosen.status_code == 200
        client.headers["x-csrf-token"] = chosen.json()["csrf"]

    def hold(loop: str, key: str) -> httpx.Response:
        return client.post(
            f"/api/v1/loops/{loop}/holds", json=body, headers={"Idempotency-Key": key}
        )

    def contact(**change: Any) -> httpx.Response:
        report = {"device_id": WRITER, "sequence": 101, "pending": 0, "proof": SECRET}
        report.update(change)
        return client.post(f"/api/v1/loops/{LOOP}/contact", json=report)

    def shown() -> dict[str, str]:
        listed = client.get("/api/v1/stations").json()["stations"]
        return {s["loop_id"]: s["readiness"] for s in listed}

    body = {
        "device_id": WRITER,
        "observed_at": datetime.now(UTC).isoformat(),
        "policy_version": "lab-1",
        "kind": "tds",
        "value": "61",
        "unit": "ppm",
        "limit": "50",
    }
    key = str(uuid4())
    assert hold(LOOP, key).status_code == 401
    choose("avery", FIRST)
    before = shown()
    # The database proof left a hold open on this loop.
    assert before[LOOP] == "held"
    saved = hold(OTHER_LOOP, key)
    assert (saved.status_code, saved.json()["hold_id"]) == (201, key), saved.text
    again = hold(OTHER_LOOP, key)
    assert (again.status_code, again.json()) == (200, saved.json())
    assert shown() == {**before, OTHER_LOOP: "held"}
    # Contact, even with an empty queue, leaves the hold in place.
    assert contact().json()["code"] == "writer_not_proven"
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE writer_contact SET proof_hash=%s WHERE device_id=%s",
            (sha256(SECRET.encode()).hexdigest(), WRITER),
        )
    answer = contact(holds=[key])
    assert answer.status_code == 200, answer.text
    assert (answer.json()["readiness"], answer.json()["released"]) == ("held", [])
    assert contact().json()["code"] == "stale_contact"
    assert contact(device_id=key).json()["code"] == "writer_not_designated"
    release = client.post(
        f"/api/v1/loops/{LOOP}/release",
        json={
            "released_at": datetime.now(UTC).isoformat(),
            "policy_revision": 1,
            "readings": [key],
            "proof_id": key,
            "reason": "lab_check",
        },
        headers={"Idempotency-Key": str(uuid4()), "If-Match": '"1"'},
    )
    assert release.status_code == 403, release.text

    choose("blair", SECOND)
    # The same loop identifiers exist here. An earlier proof holds another loop.
    there = shown()
    assert (there[LOOP], there[OTHER_LOOP]) == ("released", "released"), there
    assert contact(sequence=102).json()["code"] == "writer_not_designated"
    assert hold(str(uuid4()), str(uuid4())).json()["code"] == "unknown_loop"
    print("Verified loop holds and writer contact over HTTP.")
