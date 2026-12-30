"""Download the centre summary over real HTTP and lose access to it.

Loaded after the weekly metric journey, on the same server and database.
"""

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine, text

A, B, SITE, X = (str(UUID(int=i)) for i in (1, 2, 3, 5))
BLAIR = "6eab261a-6fc6-4779-bd00-000000000002"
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

    with admin.connect() as conn:
        today: date = conn.exec_driver_sql(
            "SELECT timezone(timezone, now())::date FROM site WHERE operator_id=%s AND id=%s",
            (A, SITE),
        ).scalar_one()
    choose("blair", FIRST)
    week = (today - timedelta(days=today.weekday())).isoformat()
    computed = client.post(
        "/api/v1/metrics/runs",
        json={"occurred_at": datetime.now(UTC).isoformat(), "week_start": week},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert computed.status_code == 201, computed.text
    run = computed.json()["run"]
    path = f"/api/v1/summaries/{run['run_id']}"
    found = client.get(path)
    assert found.status_code == 200, found.text
    summary = found.json()["summary"]
    assert summary["run"] == run
    # The count journey left at least one open difference.
    assert summary["outstanding"] == len(summary["cases"]) >= 1
    assert "patient" not in found.text
    # The invoice journey left results. Its own pages stay closed to a manager.
    assert summary["billing"]["last_compared"] is not None
    assert client.get("/api/v1/billing/reviews").status_code == 403

    document = client.get(path + "/pdf")
    assert document.status_code == 200
    assert document.headers["content-type"] == "application/pdf"
    assert document.headers["cache-control"] == "no-store"
    assert document.headers["content-disposition"].startswith("attachment;")
    assert document.content.startswith(b"%PDF-1.4")
    assert found.json()["digest"].encode() in document.content
    assert client.get(path + "/pdf").content == document.content
    assert client.get(f"/api/v1/summaries/{uuid4()}/pdf").status_code == 404

    # The link gives nothing to another role, another operator or a lost grant.
    choose("avery", FIRST)
    assert client.get(path + "/pdf").status_code == 403
    choose("blair", SECOND)
    assert client.get(path + "/pdf").status_code == 403
    choose("blair", FIRST)
    assert client.get(path + "/pdf").status_code == 200
    # The one role that opens this place for Blair now. Ended ones stay as they are.
    held = text("""SELECT id FROM assignment WHERE principal_id = :person
                       AND operator_id = :operator AND site_id = :site
                       AND entity_id = :entity AND relation = 'manager'
                       AND revoked_at IS NULL AND now() BETWEEN starts_at AND expires_at""")
    change = text("""UPDATE assignment SET revoked_at = CASE WHEN :on THEN now() END
                     WHERE id = ANY(:ids) AND operator_id = :operator""")
    place = {"person": BLAIR, "operator": A, "site": SITE, "entity": X}
    with admin.begin() as conn:
        grant = {"ids": list(conn.scalars(held, place)), "operator": A}
        assert conn.execute(change, {**grant, "on": True}).rowcount >= 1
    try:
        for link in (path, path + "/pdf"):
            assert client.get(link).status_code in (401, 403)
    finally:
        with admin.begin() as conn:
            conn.execute(change, {**grant, "on": False})
    client.cookies.clear()
    assert client.get(path + "/pdf").status_code == 401
    print("Verified the centre summary, its document and denied access over HTTP.")
