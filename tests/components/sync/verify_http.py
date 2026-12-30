"""Send one device's offline work over real HTTP, twice."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine

A, SITE, X = (str(UUID(int=i)) for i in (1, 3, 5))
HERE = {"operator_id": A, "site_id": SITE, "entity_id": X}
AVERY = "6eab261a-6fc6-4779-bd00-000000000001"


def exercise(
    admin: Engine, client: httpx.Client, login: Callable[[httpx.Client, str], str]
) -> None:
    now = datetime.now(UTC)
    device, event = uuid4(), uuid4()
    # Its enrolment by a manager has its own proof. This needs only the row.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            """INSERT INTO sync_device (operator_id,site_id,entity_id,device_id,key_ref,
                   enrolled_event_id,actor_id)
               SELECT %s,%s,%s,%s,'safe/http',event_id,%s FROM observation
               WHERE operator_id=%s LIMIT 1""",
            (A, SITE, X, device, AVERY, A),
        )
    path = f"/api/v1/devices/{device}/sync"

    def sent(sequence: int, at: datetime, id: UUID) -> dict[str, Any]:
        request = dict(
            meter_id=str(uuid4()), value="9", unit="ppm", captured_at=at.isoformat()
        )
        return dict(
            sequence=sequence,
            event_id=str(id),
            recorded_by=AVERY,
            body=dict(kind="reading", request=request),
        )

    batch = {
        "proof": "s" * 64,
        "events": [
            sent(1, now, event),
            sent(2, now - timedelta(days=30), uuid4()),
        ],
    }
    client.headers["x-csrf-token"] = login(client, "avery")
    chosen = client.post("/api/v1/me/context", json=HERE)
    assert chosen.status_code == 200
    client.headers["x-csrf-token"] = chosen.json()["csrf"]
    answers = [client.post(path, json=batch) for _ in range(2)]
    assert [a.status_code for a in answers] == [200, 200], answers[0].text
    first, second = (a.json()["results"] for a in answers)
    assert first == second
    assert [(r["status"], r["reason"]) for r in first] == [
        ("quarantined", "unknown_meter"),
        ("quarantined", "no_cover"),
    ]
    unknown = client.post(f"/api/v1/devices/{uuid4()}/sync", json=batch)
    assert (unknown.status_code, unknown.json()["code"]) == (404, "unknown_device")
    enrol = {"occurred_at": now.isoformat(), "key_ref": "safe/other"}
    denied = client.post(
        f"/api/v1/devices/{uuid4()}/enrol",
        json=enrol,
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert denied.status_code == 403
    assert client.get("/api/v1/sync/quarantine").status_code == 403
    print("Verified device replay over HTTP.")
