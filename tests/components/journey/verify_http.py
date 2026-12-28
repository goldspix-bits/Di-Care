"""Work one synthetic shift over real HTTP, from an empty database to a PDF.

The runner loads this beside the identity and session HTTP proofs, whose named
login and server it reuses, and beside seed.py and totals.py.
"""

import os
import re
import secrets
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from functools import partial
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

import httpx
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

A, B, SITE, X, COVER = (str(UUID(int=i)) for i in (1, 2, 3, 5, 8))
FIRST = {"operator_id": A, "site_id": SITE, "entity_id": X}
SECOND = {**FIRST, "operator_id": B}
STATION, LOOP = (str(UUID(int=i)) for i in (901, 902))
Login = Callable[[httpx.Client, str], str]


def now() -> str:
    return datetime.now(UTC).isoformat()


class Desk:
    """One browser-like client with a chosen person and context."""

    def __init__(self, client: httpx.Client, login: Login) -> None:
        self.client, self.login = client, login

    def choose(self, name: str, context: dict[str, str]) -> None:
        self.client.headers["x-csrf-token"] = self.login(self.client, name)
        chosen = self.client.post("/api/v1/me/context", json=context)
        assert chosen.status_code == 200
        self.client.headers["x-csrf-token"] = chosen.json()["csrf"]

    def get(self, path: str, **params: str) -> Any:
        response = self.client.get("/api/v1/" + path, params=params)
        assert response.status_code == 200, (path, response.text)
        return response.json()

    def send(
        self,
        path: str,
        body: dict[str, Any],
        version: int | None = None,
        key: str | None = None,
    ) -> httpx.Response:
        headers = {"Idempotency-Key": key or str(uuid4())}
        if version is not None:
            headers["If-Match"] = f'"{version}"'
        return self.client.post("/api/v1/" + path, json=body, headers=headers)

    def save(self, path: str, body: dict[str, Any], version: int | None = None) -> Any:
        """Send, lose the reply and send again. Both must give the same result.

        Another time under the same key is refused, and changes nothing.
        """
        key = str(uuid4())
        first = self.send(path, body, version, key)
        assert first.status_code == 201, (path, first.text)
        again = self.send(path, body, version, key)
        assert again.status_code == 200 and again.json() == first.json(), path
        at = "counted_at" if "counted_at" in body else "occurred_at"
        other = self.send(path, {**body, at: now()}, version, key)
        refused(other, 409, "command_conflict")
        return first.json()


def refused(response: httpx.Response, status: int, code: str) -> None:
    assert (response.status_code, response.json()["code"]) == (status, code), (
        response.text
    )


def nurse(
    content: bytes, day: date, admin: Engine, client: httpx.Client, login: Login
) -> None:
    desk = Desk(client, login)
    assert client.get("/api/v1/kits").status_code == 401
    desk.choose("avery", FIRST)

    def upload(data: bytes) -> httpx.Response:
        return client.post(
            "/api/v1/rosters/commit",
            params={"source_date": str(day), "occurred_at": now()},
            content=data,
            headers={
                "content-type": "text/csv",
                "Idempotency-Key": str(uuid4()),
                "X-Roster-SHA256": sha256(data).hexdigest(),
            },
        )

    # A file for another site is not accepted. The corrected file is sent twice.
    wrong = content.replace(SITE.encode(), str(UUID(int=4)).encode())
    preview = client.post(
        "/api/v1/rosters/preview", content=wrong, headers={"content-type": "text/csv"}
    )
    assert preview.status_code == 200 and not preview.json()["preview"]["accepted"]
    assert upload(wrong).status_code == 422
    first, second = upload(content), upload(content)
    assert first.status_code == 201 and first.json()["bookings"] == 6
    assert second.json()["batch"] == first.json()["batch"]
    roster = desk.get("rosters", service_date=str(day))
    assert roster["counts"]["draft"] == 6 and len(roster["sessions"]) == 6
    drafts = {s["source_booking_id"]: s for s in roster["sessions"]}

    def loop(status: str) -> None:
        with admin.begin() as conn:
            conn.exec_driver_sql(
                """UPDATE centre_loop SET version=version+1, status=%s,
                    confirmed_version=version+1, confirmed_at=now() WHERE loop_id=%s""",
                (status, LOOP),
            )

    def begin(n: int) -> dict[str, Any]:
        (station,) = desk.get("stations")["stations"]
        return {
            "occurred_at": now(),
            "station_id": STATION,
            "loop_id": LOOP,
            "loop_version": station["loop_version"],
            "patient_confirmed": True,
        }

    def session(n: int) -> str:
        return f"sessions/{drafts[f'SHIFT-{n}']['session_id']}"

    loop("held")
    refused(desk.send(session(1) + "/start", begin(1), 1), 409, "release_held")
    loop("released")
    for n in (1, 2, 3, 6):
        desk.save(session(n) + "/start", begin(n), 1)

    (kit,) = desk.get("kits")["kits"]
    lots = {
        code: desk.get("lots", code="LOT-" + code)["lots"][0]
        for code in ("DZ", "TUBING", "SALINE", "SALINE-ALT")
    }

    def scan(serial: str, saline: str = "SALINE", **extra: Any) -> dict[str, Any]:
        lines: list[dict[str, Any]] = [
            {"line_id": str(uuid4()), "lot_id": lots[code]["lot_id"], "quantity": n}
            for code, n in (("TUBING", "1"), (saline, "0.5"))
        ]
        if saline != "SALINE":
            lines[1] |= {
                "substituted_for": lots["SALINE"]["item_id"],
                "substitution_reason": "out_of_stock",
            }
        return {
            "occurred_at": now(),
            "serial": serial,
            "serial_version": desk.get("serials/" + serial)["version"],
            "capture": "barcode",
            "kit": {"recipe_id": kit["recipe_id"], "components": lines},
            **extra,
        }

    desk.save(session(1) + "/uses", scan("SYN-DZ-1"), 2)
    refused(
        desk.send(session(1) + "/uses", scan("SYN-DZ-5"), 2),
        409,
        "use_already_recorded",
    )
    refused(desk.send(session(2) + "/uses", scan("SYN-DZ-1"), 2), 409, "wrong_patient")
    desk.save(session(2) + "/uses", scan("SYN-DZ-2", "SALINE-ALT"), 2)
    refused(
        desk.send(session(3) + "/uses", scan("SYN-OWN-3"), 2), 422, "byo_check_required"
    )
    seen = {"serial_matches": True, "model_matches": True, "not_expired": True}
    own = desk.save(session(3) + "/uses", scan("SYN-OWN-3", byo_check=seen), 2)
    assert [m["kind"] for m in own["use"]["movements"]] == ["use", "use"]
    typed = scan("SYN-DZ-4", capture="manual", capture_reason="label_damaged")
    desk.save(session(6) + "/uses", typed, 2)

    ends = {n: {"outcome": "completed"} for n in (1, 3, 6)}
    ends[2] = {"outcome": "shortened", "reason": "power_failure"}
    # The service cannot reach the invoices, comparisons and figures. Care ends anyway.
    # Meanwhile somebody turns the pages of the roster, two sessions at a time.
    down = "ON invoice_fact, comparison_case, metric_run"
    with admin.begin() as conn:
        conn.exec_driver_sql(f"REVOKE ALL {down} FROM journey_app")
    turned: list[str] = []
    page: dict[str, str] = {}
    for n, outcome in ends.items():
        if len(turned) < 6:
            part = desk.get("rosters", service_date=str(day), limit="2", **page)
            assert sum(part["counts"].values()) == 6
            turned += [s["session_id"] for s in part["sessions"]]
            page = {"cursor": part["next_cursor"]}
        desk.save(session(n) + "/finish", {"occurred_at": now(), **outcome}, 2)
    assert sorted(turned) == sorted(s["session_id"] for s in roster["sessions"])
    assert page == {"cursor": None}
    with admin.begin() as conn:
        conn.exec_driver_sql(f"GRANT SELECT, INSERT {down} TO journey_app")

    def undelivered(n: int, **body: Any) -> tuple[str, dict[str, Any]]:
        booking = drafts[f"SHIFT-{n}"]["booking_id"]
        return f"bookings/{booking}/outcome", {"occurred_at": now(), **body}

    waste = {
        "line_id": str(uuid4()),
        "item_id": lots["DZ"]["item_id"],
        "lot_id": lots["DZ"]["lot_id"],
        "quantity": "1",
    }
    cancelled = {"outcome": "cancelled", "reason": "patient_declined"}
    refused(
        desk.send(*undelivered(4, **cancelled, opened=[waste]), 1),
        422,
        "serial_required",
    )
    opened = [{**waste, "serial": "SYN-DZ-3"}]
    desk.save(*undelivered(4, **cancelled, opened=opened), 1)
    desk.save(*undelivered(5, outcome="missed", reason="patient_absent"), 1)
    final = desk.get("rosters", service_date=str(day))
    assert final["counts"] == {
        "draft": 0, "started": 0, "completed": 3, "shortened": 1, "cancelled": 1,
        "missed": 1,
    }  # fmt: skip

    # Six dialyzers should remain. The shelf holds two.
    counted = [
        {
            "item_id": lots[code]["item_id"],
            "lot_id": lots[code]["lot_id"],
            "observed": observed,
            "unit_cost": {"minor": cost, "currency": "INR"},
        }
        for code, observed, cost in (("DZ", "2", 60_000), ("TUBING", "16", 1_000))
    ]
    desk.save("counts", {"counted_at": now(), "lines": counted})
    assert desk.get("variance-cases")["open_cases"] == 1

    # The other operator uses the same identifiers and sees nothing.
    desk.choose("blair", SECOND)
    assert desk.get("rosters", service_date=str(day))["sessions"] == []
    assert desk.get("variance-cases")["open_cases"] == 0
    refused(client.get("/api/v1/" + session(1)), 404, "not_found")
    refused(client.get("/api/v1/serials/SYN-DZ-1"), 404, "not_found")


def biller(day: date, admin: Engine, client: httpx.Client, login: Login) -> None:
    desk = Desk(client, login)
    desk.choose("blair", FIRST)
    assert client.get("/api/v1/kits").status_code == 403
    desk.save("billing/comparisons", {"occurred_at": now(), "service_date": str(day)})
    lines = [
        {
            "source": "ledger",
            "line_ref": f"INV-{n}",
            "revision": 1,
            "source_booking_id": f"SHIFT-{n}",
            "service_date": str(day),
            "code": "HD-FIRST",
            "amount_minor": amount,
            "currency": "INR",
            "ownership": "FIRST",
        }
        for n, amount in ((1, 250_000), (2, 260_000), (3, 250_000), (4, 250_000))
    ]
    desk.save("billing/invoices", {"occurred_at": now(), "lines": lines})
    reviews = desk.get("billing/reviews", limit="200")["reviews"]
    assert sorted(r["state"] for r in reviews) == [*["mismatch"] * 3, "pending"]


def manager(day: date, admin: Engine, client: httpx.Client, login: Login) -> None:
    desk = Desk(client, login)
    desk.choose("blair", FIRST)
    week = day - timedelta(days=day.weekday())
    body = {"occurred_at": now(), "week_start": str(week)}
    run = desk.save("metrics/runs", body)["run"]
    path = f"/api/v1/summaries/{run['run_id']}"
    data, document = client.get(path), client.get(path + "/pdf")
    assert data.status_code == document.status_code == 200
    summary = data.json()["summary"]
    assert (summary["outstanding"], summary["exposure"]) == (
        1,
        [{"currency": "INR", "minor": "240000"}],
    )
    shown = b"\n".join(re.findall(rb"\((.*)\) Tj", document.content)).decode("cp1252")
    shown = shown.replace("\\(", "(").replace("\\)", ")")
    for expected in (
        "Every dialyzer scanned: 3 of 4 (75.0%)",
        "Dialyzer recorded without a scan: 1 of 4 (25.0%)",
        "No dialyzer recorded: 0 of 4 (0.0%)",
        "Estimated exposure: INR 2,400.00",
        "DZ, lot LOT-DZ: -4 each. Exposure INR 2,400.00.",
        "Matched: 1",
        "Waiting for an invoice: 1",
        "Different from the delivered session: 3",
        "Expected INR 2,500.00. Invoiced INR 2,600.00.",
        "Expected INR 1,500.00. Invoiced INR 2,500.00.",
        "No charge expected. Invoiced INR 2,500.00.",
        data.json()["digest"],
    ):
        assert expected in shown, (expected, shown)
    billing = summary["billing"]
    assert sorted(i["source_booking_id"] for i in billing["items"]) == [
        "SHIFT-2", "SHIFT-3", "SHIFT-4",
    ]  # fmt: skip
    assert (billing["outstanding"], billing["not_compared"]) == (3, 0)
    # The document names bookings, never patients. Billing itself stays closed.
    assert "SYN-1" not in shown
    assert client.get("/api/v1/billing/reviews").status_code == 403

    # The link alone is worth nothing.
    for person, context in (("avery", FIRST), ("blair", SECOND)):
        desk.choose(person, context)
        assert client.get(path + "/pdf").status_code == 403
    desk.choose("blair", FIRST)
    assert client.get(path + "/pdf").content == document.content
    with admin.begin() as conn:
        changed = conn.execute(
            text(
                "UPDATE assignment SET revoked_at=now() WHERE operator_id=:a AND id=:g"
            ),
            {"a": A, "g": COVER},
        )
        assert changed.rowcount == 1
    assert client.get(path + "/pdf").status_code in (401, 403)


def main(
    login: Login, serve: Callable[..., None], seed: Any, verify: Callable[..., None]
) -> None:
    """Install into a new database, work the shift and check what it left."""
    source = make_url(os.environ["DATABASE_URL"])
    assert source.host == "postgres" and source.database == "di_care"
    name = "core_journey"
    with create_engine(source, isolation_level="AUTOCOMMIT").connect() as conn:
        conn.exec_driver_sql(f"CREATE DATABASE {name}")
    url, password = source.set(database=name), secrets.token_hex(24)
    os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
    command.upgrade(Config("alembic.ini"), "head")
    os.environ["DATABASE_URL"] = source.render_as_string(hide_password=False)
    admin = create_engine(url)
    day = seed["seed"](admin, "journey_app", "journey_store", password)
    runtime = url.set(username="journey_app", password=password)
    shift = partial(nurse, seed["roster"](day), day)
    serve(admin, runtime, login, "billing", (shift, partial(biller, day)))
    serve(admin, runtime, login, "manager", (partial(manager, day),))
    verify(admin, day)
    admin.dispose()
    print("Verified one shift from a fresh install to the centre summary over HTTP.")
