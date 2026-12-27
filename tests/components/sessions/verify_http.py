"""Drive a named login, roster import and every outcome over real HTTP.

Run via stdin after the PostgreSQL proof, on the disposable database it leaves.
`login` comes from the identity HTTP proof, which the runner loads beside this file.
"""

import json
import os
import secrets
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from typing import Any
from uuid import UUID, uuid4

import httpx
import uvicorn
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import URL, make_url

ORIGIN = "http://127.0.0.1:8765"
ISSUER = "http://oidc:8080/realms/di-care-demo"
A, B, SITE, X, GRANT, COVER = (str(UUID(int=i)) for i in (1, 2, 3, 5, 7, 8))
AVERY = "6eab261a-6fc6-4779-bd00-000000000001"
BLAIR = "6eab261a-6fc6-4779-bd00-000000000002"
FIRST = {"operator_id": A, "site_id": SITE, "entity_id": X}
SECOND = {**FIRST, "operator_id": B}
STATION, LOOP, ITEM, LOT = (str(UUID(int=i)) for i in (901, 902, 904, 905))
DAY = "2026-02-02"
CSV = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"


def now() -> str:
    return datetime.now(UTC).isoformat()


def exercise(
    admin: Engine, client: httpx.Client, login: Callable[[httpx.Client, str], str]
) -> None:
    content = CSV + "".join(
        f"WEB-{n},{SITE},{DAY},AM,PT-{n},HD,PAYER\n" for n in range(1, 7)
    )

    def choose(name: str, context: dict[str, str]) -> None:
        client.headers["x-csrf-token"] = login(client, name)
        chosen = client.post("/api/v1/me/context", json=context)
        assert chosen.status_code == 200
        client.headers["x-csrf-token"] = chosen.json()["csrf"]

    def upload(key: str, moment: str) -> httpx.Response:
        return client.post(
            "/api/v1/rosters/commit",
            params={"source_date": DAY, "occurred_at": moment},
            content=content.encode(),
            headers={
                "content-type": "text/csv",
                "Idempotency-Key": key,
                "X-Roster-SHA256": sha256(content.encode()).hexdigest(),
            },
        )

    def send(
        path: str, version: int, body: dict[str, Any], key: str | None = None
    ) -> httpx.Response:
        return client.post(
            "/api/v1/" + path,
            json={"occurred_at": now(), **body},
            headers={
                "Idempotency-Key": key or str(uuid4()),
                "If-Match": f'"{version}"',
            },
        )

    def code(response: httpx.Response, status: int) -> str:
        assert response.status_code == status, (response.status_code, response.text)
        body = response.json()
        assert set(body) == {"code", "correlation_id", "retry", "fields"}
        return str(body["code"])

    assert (
        client.get("/api/v1/rosters", params={"service_date": DAY}).status_code == 401
    )
    choose("avery", FIRST)
    preview = client.post(
        "/api/v1/rosters/preview",
        content=content.encode(),
        headers={"content-type": "text/csv"},
    )
    assert preview.status_code == 200
    assert len(preview.json()["preview"]["accepted"]) == 6

    # Six bookings sent twice make six drafts, with or without the first reply.
    key, moment = str(uuid4()), now()
    saved = upload(key, moment)
    assert saved.status_code == 201 and saved.json()["bookings"] == 6
    repeated = upload(key, moment)
    assert repeated.status_code == 200 and repeated.json() == saved.json()
    assert upload(str(uuid4()), moment).json()["batch"] == saved.json()["batch"]
    roster = client.get("/api/v1/rosters", params={"service_date": DAY}).json()
    assert roster["counts"] == {
        "draft": 6,
        "started": 0,
        "completed": 0,
        "shortened": 0,
        "cancelled": 0,
        "missed": 0,
    }
    drafts = {s["source_booking_id"]: s for s in roster["sessions"]}
    assert sorted(drafts) == [f"WEB-{n}" for n in range(1, 7)]

    def station() -> dict[str, Any]:
        listed = client.get("/api/v1/stations").json()["stations"]
        (found,) = [s for s in listed if s["station_id"] == STATION]
        return dict(found)

    def start(name: str, key: str | None = None, **change: Any) -> httpx.Response:
        body = {
            "station_id": STATION,
            "loop_id": LOOP,
            "loop_version": station()["loop_version"],
            "patient_confirmed": True,
            **change,
        }
        return send(f"sessions/{drafts[name]['session_id']}/start", 1, body, key)

    def hold(status: str) -> None:
        with admin.begin() as conn:
            conn.exec_driver_sql(
                """UPDATE centre_loop SET version=version+1, status=%s,
                    confirmed_version=version+1, confirmed_at=now(),
                    confirmed_until=now()+interval '1 hour'
                    WHERE operator_id=%s AND entity_id=%s AND loop_id=%s""",
                (status, A, X, LOOP),
            )

    hold("held")
    assert station()["readiness"] == "held"
    assert code(start("WEB-1"), 409) == "release_held"
    assert (
        client.get(f"/api/v1/sessions/{drafts['WEB-1']['session_id']}").json()["state"]
        == "draft"
    )
    hold("released")
    assert station()["readiness"] == "released"
    assert code(start("WEB-1", patient_confirmed=False), 422) == "invalid_request"

    lost, body = str(uuid4()), {"occurred_at": now()}
    assert client.get(f"/api/v1/receipts/{lost}").status_code == 404
    begun = start("WEB-1", lost, **body)
    assert begun.status_code == 201
    receipt = client.get(f"/api/v1/receipts/{lost}")
    assert receipt.status_code == 200 and receipt.json() == begun.json()["receipt"]
    retried = start("WEB-1", lost, **body)
    assert retried.status_code == 200 and retried.json() == begun.json()
    assert start("WEB-2").status_code == 201

    # The hold arrives during care. Both sessions can still end.
    hold("held")
    running = f"sessions/{drafts['WEB-1']['session_id']}/finish"
    done = send(running, 2, {"outcome": "completed"})
    assert done.status_code == 201
    assert done.json()["session"]["disposition"]["status"] == "review"
    assert code(send(running, 3, {"outcome": "completed"}), 409) == "session_ended"
    assert (
        send(
            f"sessions/{drafts['WEB-2']['session_id']}/finish",
            2,
            {"outcome": "shortened", "reason": "power_failure"},
        ).status_code
        == 201
    )
    waste = {"line_id": str(uuid4()), "item_id": ITEM, "lot_id": LOT, "quantity": "1"}
    cancelled = send(
        f"bookings/{drafts['WEB-3']['booking_id']}/outcome",
        1,
        {"outcome": "cancelled", "reason": "patient_declined", "opened": [waste]},
    )
    assert cancelled.status_code == 201
    assert cancelled.json()["session"]["opened"] == [{**waste, "serial": None}]
    assert (
        send(
            f"bookings/{drafts['WEB-4']['booking_id']}/outcome",
            1,
            {"outcome": "missed", "reason": "patient_absent"},
        ).status_code
        == 201
    )
    final = client.get("/api/v1/rosters", params={"service_date": DAY}).json()
    assert final["counts"] == {
        "draft": 2,
        "started": 0,
        "completed": 1,
        "shortened": 1,
        "cancelled": 1,
        "missed": 1,
    }
    assert {
        s["source_booking_id"]: s["disposition"] is not None for s in final["sessions"]
    } == {
        "WEB-1": True,
        "WEB-2": True,
        "WEB-3": False,
        "WEB-4": False,
        "WEB-5": False,
        "WEB-6": False,
    }

    # Another operator with the same site and entity identifiers sees none of it.
    choose("blair", SECOND)
    other = client.get("/api/v1/rosters", params={"service_date": DAY}).json()
    assert other["sessions"] == [] and set(other["counts"].values()) == {0}
    target = drafts["WEB-5"]
    assert client.get(f"/api/v1/sessions/{target['session_id']}").status_code == 404
    assert client.get(f"/api/v1/receipts/{lost}").status_code == 404
    assert (
        code(
            send(
                f"bookings/{target['booking_id']}/outcome",
                1,
                {"outcome": "missed", "reason": "patient_absent"},
            ),
            404,
        )
        == "not_found"
    )

    with admin.connect() as conn:
        assert conn.exec_driver_sql(
            """SELECT payload->>'source_booking_id', state FROM care_session s
               JOIN import_row r ON (r.operator_id,r.batch_id,r.line)
                    =(s.operator_id,s.batch_id,s.line)
               WHERE payload->>'service_date'=%s ORDER BY 1""",
            (DAY,),
        ).all() == [
            ("WEB-1", "completed"),
            ("WEB-2", "shortened"),
            ("WEB-3", "cancelled"),
            ("WEB-4", "missed"),
            ("WEB-5", "draft"),
            ("WEB-6", "draft"),
        ]


Login = Callable[[httpx.Client, str], str]
Journey = Callable[[Engine, httpx.Client, Login], None]


def serve(
    admin: Engine,
    url: URL,
    login: Login,
    role: str,
    journeys: tuple[Journey, ...],
    held_by: str = COVER,
) -> None:
    bindings = [
        dict(
            subject=person,
            role=held,
            scope={**selection, "principal_id": person, "assignment_id": grant},
        )
        for selection, person, held, grant in (
            (FIRST, AVERY, "capture", GRANT),
            (SECOND, BLAIR, "capture", GRANT),
            (FIRST, BLAIR, role, held_by),
        )
    ]
    with TemporaryDirectory() as folder:
        path = Path(folder) / "identity.json"
        path.write_text(
            json.dumps(
                dict(
                    origin=ORIGIN,
                    issuer=ISSUER,
                    client_id="di-care-local",
                    local_demo=True,
                    variance=[
                        dict(FIRST, value_threshold_minor=200_000, currency="INR")
                    ],
                    expenses={"limit_minor": 500_000, "currency": "INR"},
                    billing=[
                        dict(
                            booked_service="HD",
                            payer="PAYER",
                            ownership=ownership,
                            setting="centre",
                            contract="SYN-26",
                            package="HD",
                            service="HD-" + ownership,
                            invoice_due_days=7,
                        )
                        for ownership in ("FIRST", "REPEAT", "BYO")
                    ],
                    bindings=bindings,
                )
            )
        )
        os.environ["DI_CARE_IDENTITY_CONFIG"] = str(path)
        os.environ["IDENTITY_DATABASE_URL"] = url.render_as_string(hide_password=False)
        # The configuration is read on import, as in a new process.
        sys.modules.pop("app.main", None)
        from app.main import app, engine

        server = uvicorn.Server(
            uvicorn.Config(
                app, host="127.0.0.1", port=8765, access_log=False, log_level="warning"
            )
        )
        thread = Thread(target=server.run, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and time.monotonic() < deadline:
                time.sleep(0.05)
            assert server.started
            with httpx.Client(
                base_url=ORIGIN, headers={"Origin": ORIGIN}, trust_env=False, timeout=20
            ) as client:
                for journey in journeys:
                    client.cookies.clear()
                    journey(admin, client, login)
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            engine.dispose()
        assert not thread.is_alive()


def main(
    login: Login, database: str, *more: Journey, managed: tuple[Journey, ...] = ()
) -> None:
    """Run the journeys, then restart with Blair as a manager for `managed`."""
    source = make_url(os.environ["DATABASE_URL"])
    assert source.host == "postgres" and source.database == "di_care"
    url = source.set(database=database)
    admin = create_engine(url)
    password = secrets.token_hex(24)
    with admin.begin() as conn:
        conn.exec_driver_sql("UPDATE principal SET issuer=%s", (ISSUER,))
        # Every read over HTTP leaves a row.
        conn.exec_driver_sql("GRANT INSERT ON public.read_audit TO scope_reader")
        conn.exec_driver_sql(
            f"CREATE ROLE sessions_http LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '{password}' IN ROLE scope_reader"
        )
    runtime = url.set(username="sessions_http", password=password)
    serve(admin, runtime, login, "billing", (exercise, *more))
    if managed:
        # The database shows some records to a manager only, whatever the service says.
        # A substitute has the role of the other person, so this is an own assignment.
        own = str(uuid4())
        with admin.begin() as conn:
            conn.exec_driver_sql(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,'manager','v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (A, own, BLAIR, SITE, X),
            )
        serve(admin, runtime, login, "manager", managed, own)
    admin.dispose()
    print("Verified the roster and session journey over HTTP with named logins.")
