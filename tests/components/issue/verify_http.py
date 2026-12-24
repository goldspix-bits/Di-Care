"""Drive scans, a lost reply, waste and denials over real HTTP.

Loaded after the session HTTP journey, whose login, server and helpers it reuses.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine

A, B, SITE, X = (str(UUID(int=i)) for i in (1, 2, 3, 5))
FIRST = {"operator_id": A, "site_id": SITE, "entity_id": X}
SECOND = {**FIRST, "operator_id": B}
STATION, LOOP = (str(UUID(int=i)) for i in (901, 902))
DAY = "2026-04-06"
CSV = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"


def now() -> str:
    return datetime.now(UTC).isoformat()


def exercise(
    admin: Engine, client: httpx.Client, login: Callable[[httpx.Client, str], str]
) -> None:
    def choose(name: str, context: dict[str, str]) -> None:
        client.headers["x-csrf-token"] = login(client, name)
        chosen = client.post("/api/v1/me/context", json=context)
        assert chosen.status_code == 200
        client.headers["x-csrf-token"] = chosen.json()["csrf"]

    def send(path: str, version: int, body: dict[str, Any], key: str) -> httpx.Response:
        headers = {"Idempotency-Key": key, "If-Match": f'"{version}"'}
        return client.post("/api/v1/" + path, json=body, headers=headers)

    def get(path: str, **params: str) -> Any:
        response = client.get("/api/v1/" + path, params=params)
        assert response.status_code == 200, response.text
        return response.json()

    def code(response: httpx.Response, status: int) -> str:
        assert response.status_code == status, (response.status_code, response.text)
        return str(response.json()["code"])

    assert client.get("/api/v1/kits").status_code == 401
    choose("avery", FIRST)
    # PB brought the dialyzer labelled OWN-B in the database proof.
    content = CSV + "".join(
        f"SCAN-{n},{SITE},{DAY},AM,{patient},HD,PAYER\n"
        for n, patient in ((1, "PZ"), (2, "PB"), (3, "PZ"))
    )
    saved = client.post(
        "/api/v1/rosters/commit",
        params={"source_date": DAY, "occurred_at": now()},
        content=content.encode(),
        headers={
            "content-type": "text/csv",
            "Idempotency-Key": str(uuid4()),
            "X-Roster-SHA256": sha256(content.encode()).hexdigest(),
        },
    )
    assert saved.status_code == 201
    drafts = {
        s["source_booking_id"]: s for s in get("rosters", service_date=DAY)["sessions"]
    }
    with admin.begin() as conn:
        conn.exec_driver_sql(
            """UPDATE centre_loop SET version=version+1, status='released',
                confirmed_version=version+1, confirmed_at=now(),
                confirmed_until=now()+interval '1 hour'
                WHERE operator_id=%s AND entity_id=%s AND loop_id=%s""",
            (A, X, LOOP),
        )
    (station,) = [s for s in get("stations")["stations"] if s["station_id"] == STATION]
    for name in ("SCAN-1", "SCAN-2"):
        body = {
            "occurred_at": now(),
            "station_id": STATION,
            "loop_id": LOOP,
            "loop_version": station["loop_version"],
            "patient_confirmed": True,
        }
        path = f"sessions/{drafts[name]['session_id']}/start"
        assert send(path, 1, body, str(uuid4())).status_code == 201

    (kit,) = [k for k in get("kits")["kits"] if k["code"] == "HD-KIT"]
    (tubing,) = get("lots", code="USE-tb")["lots"]
    (saline,) = get("lots", code="USE-sl")["lots"]
    serial = get("serials/use-2")
    # The manual entry in the database proof was its first use, for patient PA.
    assert (serial["uses"], serial["state"], serial["detail"]) == (
        1,
        "HELD",
        "UNTESTED",
    )

    def scan(serial: str, version: int, **changes: Any) -> dict[str, Any]:
        lines = ((tubing, "1"), (saline, "0.5"))
        return {
            "occurred_at": now(),
            "serial": serial,
            "serial_version": version,
            "capture": "barcode",
            "kit": {
                "recipe_id": kit["recipe_id"],
                "components": [
                    {"line_id": str(uuid4()), "lot_id": lot["lot_id"], "quantity": n}
                    for lot, n in lines
                ],
            },
            **changes,
        }

    one = f"sessions/{drafts['SCAN-1']['session_id']}"
    two = f"sessions/{drafts['SCAN-2']['session_id']}"
    assert code(client.get(f"/api/v1/{one}/use"), 404) == "use_not_recorded"
    assert (
        code(send(one + "/uses", 2, scan("use-2", 1), str(uuid4())), 409)
        == "wrong_patient"
    )
    assert (
        code(
            send(one + "/uses", 2, scan("use-3", 0, capture="manual"), str(uuid4())),
            422,
        )
        == "invalid_request"
    )

    # The first reply is lost. The receipt and the repeat both recover it.
    lost, body = str(uuid4()), scan("use-3", 0)
    recorded = send(one + "/uses", 2, body, lost)
    assert recorded.status_code == 201, recorded.text
    assert get(f"receipts/{lost}") == recorded.json()["receipt"]
    repeated = send(one + "/uses", 2, body, lost)
    assert repeated.status_code == 200 and repeated.json() == recorded.json()
    assert get(one + "/use") == recorded.json()["use"]
    assert [m["quantity"] for m in recorded.json()["use"]["movements"]] == [
        "-1",
        "-1",
        "-0.5",
    ]

    owned = get("serials/own-b")
    seen = {"serial_matches": True, "model_matches": True, "not_expired": True}
    attempt = scan("own-b", owned["version"])
    assert code(send(two + "/uses", 2, attempt, str(uuid4())), 409) == "serial_in_use"
    with admin.connect() as conn:
        # End the session that still holds it, as its own nurse would.
        holder: UUID = conn.exec_driver_sql(
            """SELECT session_id FROM serial_use u JOIN serial_unit s ON s.id=u.serial_id
               WHERE s.serial='OWN-B'"""
        ).scalar_one()
    done = send(
        f"sessions/{holder}/finish",
        2,
        {"occurred_at": now(), "outcome": "completed"},
        str(uuid4()),
    )
    assert done.json()["session"]["disposition"]["ownership"] == "BYO"
    attempt = scan("own-b", owned["version"])
    # Used once, so it needs an approved policy and a passed test.
    assert code(send(two + "/uses", 2, attempt, str(uuid4())), 409) == (
        "release_missing"
    )
    test = {
        "tested_at": now(), "volume_pct": 90, "leak_passed": True,
        "disinfectant_clear": True, "label_readable": True, "evidence_ref": "FORM-1",
    }  # fmt: skip
    tests = "serials/own-b/release-tests"
    assert code(send(tests, 0, test, str(uuid4())), 409) == "reuse_not_approved"
    with admin.begin() as conn:
        # How two people approve it is proved with the policies.
        conn.exec_driver_sql(
            """WITH known AS (
                   SELECT event_id, row_number() OVER (ORDER BY event_id) AS n
                   FROM observation WHERE operator_id = %(a)s
               ), policy AS (
                   INSERT INTO reuse_policy (operator_id, site_id, entity_id, id, max_uses,
                       min_volume_pct, evidence_ref, reason, actor_id)
                   SELECT %(a)s::uuid, %(site)s::uuid, %(x)s::uuid, event_id, 5, 80, 'IFU-1', 'synthetic',
                       (SELECT actor_id FROM serial_unit WHERE serial = 'OWN-B')
                   FROM known WHERE n = 1 RETURNING *
               )
               INSERT INTO reuse_decision (operator_id, site_id, entity_id, id, policy_id,
                   verdict, reason, proof_id, actor_id)
               SELECT p.operator_id, p.site_id, p.entity_id, k.event_id, p.id, 'approve',
                   'synthetic', gen_random_uuid(), p.actor_id
               FROM policy p, known k WHERE k.n = 2""",
            {"a": A, "site": SITE, "x": X},
        )
    ready = send(tests, 0, test, str(uuid4()))
    assert ready.status_code == 201, ready.text
    assert ready.json()["serial"]["state"] == "AVAILABLE"
    attempt = scan("own-b", ready.json()["serial"]["version"])
    assert (
        code(send(two + "/uses", 2, attempt, str(uuid4())), 422) == "byo_check_required"
    )
    own = send(two + "/uses", 2, {**attempt, "byo_check": seen}, str(uuid4()))
    assert own.status_code == 201, own.text
    assert own.json()["use"]["ownership"] == "BYO"
    assert [m["kind"] for m in own.json()["use"]["movements"]] == ["use", "use"]

    # Another operator learns nothing from the same identifiers.
    choose("blair", SECOND)
    for path in ("serials/use-3", one + "/use"):
        assert code(client.get("/api/v1/" + path), 404) == "not_found"
    assert get("kits") == {"kits": []}
    assert get("lots", code="USE-tb") == {"lots": []}
    assert code(send(one + "/uses", 2, scan("use-3", 1), str(uuid4())), 404) == (
        "not_found"
    )

    with admin.connect() as conn:
        assert conn.exec_driver_sql(
            """SELECT r.payload->>'source_booking_id', m.kind, sum(m.qty_signed)::text
               FROM stock_movement m JOIN care_session s ON s.id=m.session_id
               JOIN import_row r ON (r.operator_id,r.batch_id,r.line)
                    =(s.operator_id,s.batch_id,s.line)
               WHERE r.payload->>'service_date'=%s GROUP BY 1,2 ORDER BY 1,2""",
            (DAY,),
        ).all() == [
            ("SCAN-1", "issue", "-1.000000"),
            ("SCAN-1", "use", "-1.500000"),
            ("SCAN-2", "use", "-1.500000"),
        ]
    print("Verified scans, waste, a lost reply and denied scopes over HTTP.")
