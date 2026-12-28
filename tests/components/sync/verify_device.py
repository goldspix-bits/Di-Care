"""Drill two encrypted devices that were offline with the same dialyzer.

Runs outside the API image, which ships neither this client nor its driver.
"""

import json
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import uvicorn
from alembic import command
from alembic.config import Config
from fastapi import FastAPI, Request
from pydantic import ValidationError
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import URL

from app.centre.writer.routes import loop_router
from app.identity.access import Access, Binding, FixedRoles
from app.patients.keys import PatientKeys
from app.sessions.contracts import StartRequest
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused
from app.sessions.service import commit_roster, read_roster, start_session
from app.sync.contracts import DeviceRequest, SyncRequest
from app.sync.routes import sync_router
from app.sync.service import enrol_device
from devices.hold.store import Centre, Policy, Store, StoreUnavailable
from tests.components.journey.seed import RUNTIME_GRANTS, STORE_GRANTS
from tests.components.sync.verify_postgres import (
    HEADER,
    LOOP,
    LOTS,
    ONE,
    RECIPE,
    STATION,
    TUBING,
    TWO,
    seed,
)
from tools.ci.services import identity
from tools.ci.services.identity import PRIMARY, SITE

ROOT = Path(__file__).resolve().parents[3]
OFFLINE = "http://127.0.0.1:9"
DAY = date(2026, 10, 12)
PERSON = PRIMARY.principal_id

# One device. It reads one JSON command per line and answers each on one line.
DEVICE = """
import json, os, sys, time
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID
import httpx
from devices.hold.link import Link
from devices.hold.store import Answer, Store
path, key, person = sys.argv[1:]
store = Store.open(Path(path), bytes.fromhex(key))
for line in sys.stdin:
    ask = json.loads(line)
    now, answer = datetime.now(UTC), None
    if "use" in ask:
        answer = str(store.queue(UUID(person), ask["use"]).event_id)
    elif "outbox" in ask:
        answer = store.connection.execute("SELECT sequence, status FROM outbox ORDER BY 1").fetchall()
    elif "believe" in ask:
        # What the tablet would do if the server had just called the loop released.
        clock, loop = time.monotonic(), UUID(ask["believe"])
        answer = store.may_start(loop, Answer(loop, "released", 60, clock), now=now, clock=clock)
    elif "value" in ask:
        answer = store.record(UUID(ask["loop"]), "tds", ask["value"], "ppm", now, None, UUID(person)).judgement
    else:
        if ask.get("die"):
            # The server has answered, and the power fails before it is saved.
            store.settle = lambda *_: os._exit(9)
        with httpx.Client(base_url=ask["server"], timeout=5, trust_env=False) as http:
            link = Link(store, http)
            if "loop" in ask:
                found = link.report(UUID(ask["loop"]))
                answer = store.may_start(
                    UUID(ask["loop"]), found, now=now, clock=time.monotonic()
                )
            else:
                # Do not wait for the next try of the last outage.
                store.connection.execute("UPDATE outbox SET next_try = '' WHERE status = 'pending'")
                link.sync(UUID(person), now)
                answer = [[p.sequence, p.status, p.reason] for p in store.problems()]
    print(json.dumps(answer), flush=True)
"""


class Device:
    def __init__(self, path: Path, key: bytes) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-c", DEVICE, str(path), key.hex(), str(PERSON)],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )

    def tell(self, **request: Any) -> None:
        assert self.process.stdin
        self.process.stdin.write(json.dumps(request, default=str) + "\n")
        self.process.stdin.flush()

    def answer(self) -> Any:
        assert self.process.stdout
        line = self.process.stdout.readline()
        return json.loads(line) if line else "gone"

    def ask(self, **request: Any) -> Any:
        self.tell(**request)
        return self.answer()

    def kill(self) -> None:
        self.process.kill()
        self.process.communicate()


def migrate(owner: URL) -> URL:
    """Create the synthetic tenants, one shift and a login without ownership."""
    os.environ["DATABASE_URL"] = owner.render_as_string(hide_password=False)
    config = Config(str(ROOT / "alembic.ini"))
    login, password = "replay_" + secrets.token_hex(4), secrets.token_hex(24)
    admin = create_engine(owner)
    with admin.begin() as conn:
        conn.exec_driver_sql("""
            DO $$ BEGIN
                IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'scope_reader') THEN
                    CREATE ROLE scope_reader NOSUPERUSER NOBYPASSRLS;
                END IF;
            END $$
        """)
        conn.exec_driver_sql(
            f"CREATE ROLE {login} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '{password}'"
            " IN ROLE scope_reader"
        )
    command.upgrade(config, "0003")
    with admin.begin() as conn:
        identity.seed(conn)
    command.upgrade(config, "head")
    with admin.begin() as conn:
        for grants in (RUNTIME_GRANTS, STORE_GRANTS):
            conn.exec_driver_sql(grants.format(role="scope_reader"))
    runtime = owner.set(username=login, password=password)
    store = create_engine(runtime)
    seed(admin, store)
    store.dispose()
    admin.dispose()
    return runtime


@contextmanager
def served(access: Access, binding: Binding) -> Iterator[str]:
    def person(request: Request) -> tuple[str, Binding]:
        return binding.subject, binding

    app = FastAPI()
    app.add_exception_handler(Refused, refused)
    app.include_router(loop_router(access, person))
    app.include_router(sync_router(access, person, person))
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    )
    threading.Thread(target=server.run, daemon=True).start()
    deadline = time.monotonic() + 15
    while not server.started:
        assert time.monotonic() < deadline, "The test server did not start"
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True


def verify(owner: URL) -> None:
    runtime = create_engine(migrate(owner), pool_size=5, max_overflow=0)
    admin = create_engine(owner)
    nurse, manager = (
        Binding(subject=str(PERSON), role=role, scope=PRIMARY)
        for role in ("capture", "manager")
    )
    access = Access(
        runtime,
        "demo",
        (nurse, manager),
        FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )
    devices: list[Device] = []
    try:
        with (
            served(
                Access(
                    runtime,
                    "demo",
                    (nurse,),
                    FixedRoles(),
                    patients=PatientKeys(synthetic=True),
                ),
                nurse,
            ) as online,
            tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder,
        ):
            for device in (ONE, TWO):
                enrol_device(
                    access, manager.subject, manager, uuid4(), device,
                    DeviceRequest(
                        occurred_at=datetime.now(UTC), key_ref="lab/safe",
                        proof_hash="a" * 64,
                    ),
                )  # fmt: skip
            # As if from before a device had to prove itself. Its first proof stays.
            with admin.begin() as conn:
                conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
                conn.exec_driver_sql("UPDATE sync_device SET proof_hash = NULL")
            sessions = shift(access, nurse)
            drill(admin, online, sessions, Path(folder), devices)
    finally:
        for running in devices:
            running.kill()
        runtime.dispose()
        admin.dispose()
    print("Verified two encrypted devices through crashes and both reconnect orders.")


def shift(access: Access, nurse: Binding) -> list[UUID]:
    who, now = (access, nurse.subject, nurse), datetime.now(UTC)
    content = (
        HEADER + "".join(f"D{n},{SITE},{DAY},AM,D{n},HD,PAYER\n" for n in range(8))
    ).encode()
    commit_roster(*who, uuid4(), content, sha256(content).hexdigest(), DAY, now)
    sessions = []
    for view in read_roster(*who, DAY).sessions:
        sessions.append(view.session_id)
        start_session(
            *who, uuid4(), view.session_id, 1,
            StartRequest(
                occurred_at=now, station_id=STATION, loop_id=LOOP, loop_version=1,
                patient_confirmed=True,
            ),
        )  # fmt: skip
    return sessions


def drill(
    admin: Engine,
    online: str,
    sessions: list[UUID],
    folder: Path,
    devices: list[Device],
) -> None:
    keys = [secrets.token_bytes(32) for _ in range(2)]
    # Long enough that encrypted bytes never show it by chance.
    policy = "readable-policy-" + secrets.token_hex(16)
    paths = [folder / f"device-{n}.db" for n in range(2)]
    for path, key, name in zip(paths, keys, (ONE, TWO), strict=True):
        centre = Centre(PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)
        with Store.create(path, key, name, centre) as store:
            store.set_policy(
                Policy(policy, "tds", "ppm", "50", datetime.now(UTC) + timedelta(1))
            )

    def switch_on(n: int) -> Device:
        devices.append(Device(paths[n], keys[n]))
        return devices[-1]

    def use(serial: str, session: UUID) -> dict[str, Any]:
        line = dict(line_id=uuid4(), lot_id=LOTS[TUBING], quantity="1")
        request = dict(
            occurred_at=datetime.now(UTC).isoformat(), serial=serial,
            serial_version=0, capture="barcode",
            kit=dict(recipe_id=RECIPE, components=[line]),
        )  # fmt: skip
        return dict(kind="use", session_id=session, request=request)

    def server(query: str, *given: Any) -> Any:
        with admin.connect() as conn:
            row = conn.exec_driver_sql(query, given).one()
        return tuple(row) if len(row) > 1 else row[0]

    def expect(found: Any, wanted: Any) -> None:
        assert found == wanted, found

    def kept(events: list[str]) -> Any:
        """Claims, distinct records, accepted ones, reviews and movements of the unit."""
        return server(
            """SELECT count(*), count(DISTINCT o.payload),
                      count(*) FILTER (WHERE c.decision = 'accepted'),
                      count(DISTINCT m.dispute_id),
                      (SELECT count(*) FROM stock_movement s
                       WHERE s.serial_id = min(c.serial_id::text)::uuid)
               FROM serial_claim c JOIN observation o USING (operator_id, event_id)
               LEFT JOIN dispute_member m
                 ON (m.operator_id, m.claim_id) = (c.operator_id, c.event_id)
               WHERE c.event_id = ANY(%s)""",
            [UUID(event) for event in events],
        )

    # Both are offline and record a use of the same units, at the same version. The
    # first also reads over the limit. Then both lose their power.
    pair = [switch_on(0), switch_on(1)]
    events: dict[str, list[str]] = {}
    for turn, serial in enumerate(("sync-1", "sync-2")):
        events[serial] = [
            device.ask(use=use(serial, sessions[2 * turn + n]))
            for n, device in enumerate(pair)
        ]
    assert pair[0].ask(loop=LOOP, value="61") == "over"
    for device in pair:
        assert device.ask(server=OFFLINE) == []
        device.kill()

    # Without its own key, a file shows nothing. There is no readable copy beside it.
    for n, path in enumerate(paths):
        for wrong in (keys[1 - n], bytes(32)):
            try:
                Store.open(path, wrong).close()
            except StoreUnavailable:
                pass
            else:
                raise AssertionError("Another key opened the file")
        try:
            with sqlite3.connect(path) as plain:
                plain.execute("SELECT count(*) FROM outbox").fetchone()
        except sqlite3.DatabaseError:
            pass
        else:
            raise AssertionError("The file is not encrypted")
        plain.close()
    for file in folder.iterdir():
        content = file.read_bytes()
        assert not any(
            word in content
            for word in (
                policy.encode(),
                str(sessions[0]).encode(),
                events["sync-1"][0].encode(),
                b"CREATE TABLE",
            )
        ), file.name

    # After the restart, the hold still stops the loop, and nothing offline clears it.
    pair = [switch_on(0), switch_on(1)]
    expect(pair[0].ask(loop=LOOP, value="12"), "normal")
    assert pair[0].ask(loop=LOOP, server=OFFLINE) is False
    # It is the hold on the tablet that stops it, and not only the missing answer.
    assert pair[0].ask(believe=LOOP) is False
    # A release is no event that a tablet can save, so it cannot make one offline.
    try:
        SyncRequest.model_validate(
            {"events": [dict(sequence=1, event_id=uuid4(), recorded_by=PERSON,
                             body=dict(kind="release", loop_id=LOOP))]}
        )  # fmt: skip
    except ValidationError:
        pass
    else:
        raise AssertionError("A device could release a loop")
    assert server("SELECT count(*) FROM serial_claim WHERE event_id = ANY(%s)",
                  [UUID(e) for both in events.values() for e in both]) == 0  # fmt: skip

    # The second device returns first. Its power fails when the server has accepted
    # everything, but before it could note that.
    expect(pair[1].ask(server=online, die=True), "gone")
    accepted = {serial: both[1] for serial, both in events.items()}
    for event in accepted.values():
        assert kept([event])[:3] == (1, 1, 1)
    pair[1] = switch_on(1)
    expect(pair[1].ask(server=online), [])
    contested = [[1, "contested", "wrong_patient"], [2, "contested", "wrong_patient"]]
    expect(pair[0].ask(server=online), contested)
    # Everything again, from both, in the other order.
    for device in pair:
        device.ask(server=online)
    for both in events.values():
        assert kept(both) == (2, 2, 1, 1, 1)

    # The same with the first device first.
    late = [
        device.ask(use=use("sync-3", sessions[4 + n])) for n, device in enumerate(pair)
    ]
    expect(pair[0].ask(server=online), contested)
    assert pair[1].ask(server=online) == [[3, "contested", "wrong_patient"]]
    expect(kept(late), (2, 2, 1, 1, 1))

    # Both return in the same moment. Each request waits for the unit before either
    # of them could save anything.
    both = [
        device.ask(use=use("sync-4", sessions[6 + n])) for n, device in enumerate(pair)
    ]
    with admin.connect() as blocker, blocker.begin():
        blocker.exec_driver_sql(
            "SELECT FROM serial_unit WHERE normalized_serial = 'SYNC-4' FOR UPDATE"
        )
        for device in pair:
            device.tell(server=online)
        deadline = time.monotonic() + 15
        while (
            server(
                """SELECT count(*) FROM pg_stat_activity
                   WHERE datname = current_database() AND wait_event_type = 'Lock'"""
            )
            < 2
        ):
            assert time.monotonic() < deadline, "The devices did not meet"
            time.sleep(0.02)
    problems = [device.answer() for device in pair]
    lost = [
        found[-1] == [4, "contested", "wrong_patient"] for found in problems if found
    ]
    assert lost.count(True) == 1, problems
    expect(kept(both), (2, 2, 1, 1, 1))

    # Each answer is on the disk. After a restart nothing waits, so nothing is resent.
    wanted: list[Any] = [
        [[n, "contested"] for n in (1, 2)] + [[3, "accepted"]],
        [[n, "accepted"] for n in (1, 2)] + [[3, "contested"]],
    ]
    for n, device in enumerate(pair):
        fourth = (
            "contested"
            if problems[n][-1:] == [[4, "contested", "wrong_patient"]]
            else "accepted"
        )
        device.kill()
        pair[n] = switch_on(n)
        expect(pair[n].ask(outbox=True), [*wanted[n], [4, fourth]])
    assert server(
        "SELECT count(*), count(DISTINCT event_id) FROM sync_result WHERE status = 'received'"
    ) == (0, 0)

    # The hold reaches the server now, and only the server can end it.
    assert pair[0].ask(loop=LOOP, server=online) is False
    assert server("SELECT count(*), count(release_event_id) FROM loop_hold") == (1, 0)
