"""Make and read a digest over real HTTP as a manager."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine

A, B, SITE, X = (str(UUID(int=i)) for i in (1, 2, 3, 5))
BLAIR = "6eab261a-6fc6-4779-bd00-000000000002"
FIRST = {"operator_id": A, "site_id": SITE, "entity_id": X}
INBOX = "/api/v1/digests"


def exercise(
    admin: Engine, client: httpx.Client, login: Callable[[httpx.Client, str], str]
) -> None:
    now = datetime.now(UTC)
    # Far enough back to be over in every time zone.
    week = now.date() - timedelta(days=now.weekday() + 14)

    def choose(name: str, context: dict[str, str]) -> None:
        client.headers["x-csrf-token"] = login(client, name)
        chosen = client.post("/api/v1/me/context", json=context)
        assert chosen.status_code == 200
        client.headers["x-csrf-token"] = chosen.json()["csrf"]

    def make(body: dict[str, Any], key: str, start: object = week) -> httpx.Response:
        path = f"{INBOX}/weeks/{start}/revisions"
        return client.post(path, json=body, headers={"Idempotency-Key": key})

    # The setup makes Blair a manager for the service only. A digest goes to the
    # people whom the database knows as managers.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            """INSERT INTO assignment SELECT operator_id,%s,id,%s,%s,'manager','v1',
                now()-interval '1 hour',now()+interval '1 day'
               FROM principal WHERE operator_id=%s AND id=%s""",
            (uuid4(), SITE, X, A, BLAIR),
        )
    assert client.get(INBOX).status_code == 401
    choose("blair", FIRST)
    assert client.get("/api/v1/me").json()["actions"]["digest.read"]
    body = {
        "requested_at": now.isoformat(),
        "previous_revision": 0,
        "reason": "worker_was_off",
    }
    key = str(uuid4())
    made = make(body, key)
    assert made.status_code == 201, made.text
    again = make(body, key)
    assert (again.status_code, again.json()) == (200, made.json())
    twice = make(body, str(uuid4()))
    assert (twice.status_code, twice.json()["code"]) == (409, "stale_revision")
    late = make(body, str(uuid4()), week + timedelta(days=1))
    assert (late.status_code, late.json()["code"]) == (422, "invalid_week")
    digest = made.json()["digest"]
    listed = client.get(INBOX)
    assert listed.headers["cache-control"] == "no-store"
    assert digest["digest_id"] in [d["digest_id"] for d in listed.json()["digests"]]
    pooled = client.get(f"{INBOX}/weeks/{week}/rollup")
    assert pooled.headers["cache-control"] == "no-store"
    # Blair also works for the other operator, which is not part of this.
    assert [c["digest_id"] for c in pooled.json()["centres"]] == [digest["digest_id"]]
    link = f"{INBOX}/{digest['digest_id']}"
    assert client.get(link).json() == digest
    document = client.get(link + "/pdf")
    assert document.headers["content-type"] == "application/pdf"
    assert document.headers["cache-control"] == "no-store"
    assert digest["content_hash"].encode() in document.content

    # The link alone gives nothing to anybody else, or after logging out.
    choose("avery", FIRST)
    for path in (INBOX, f"{INBOX}/weeks/{week}/rollup", link, link + "/pdf"):
        assert client.get(path).status_code == 403
    client.cookies.clear()
    assert client.get(link + "/pdf").status_code == 401
    print("Verified the weekly digest over HTTP.")
