"""Drill two device processes against the real routes and database.

Runs outside the API image, which ships neither this client nor its driver.
"""

import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import uvicorn
from alembic import command
from alembic.config import Config
from fastapi import FastAPI, Request
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import URL

from app.centre.readings.contracts import ReadingRequest, ReleaseRequest
from app.centre.readings.service import read_loop, record_reading, release_loop
from app.centre.writer.routes import loop_router
from app.centre.writer.service import blocks
from app.identity.access import Access, Binding, FixedRoles
from app.identity.proof import Evidence, issue_proof
from app.identity.scope import scoped_transaction
from app.patients.keys import PatientKeys
from app.sessions.contracts import StartRequest
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused, session_router
from app.sessions.service import commit_roster, read_roster, start_session
from devices.hold.store import Centre, Policy, Store
from tests.components.hold.verify_postgres import (
    DAY,
    HEADER,
    LOOP,
    OTHER_LOOP,
    OTHER_STATION,
    OWNER,
    STATION,
    WRITER,
    seed,
)
from tests.components.readings import verify_postgres as releases
from tools.ci.services import identity
from tools.ci.services.identity import BLAIR, PRIMARY, SITE

ROOT = Path(__file__).resolve().parents[3]
OFFLINE = "http://127.0.0.1:9"
METER = UUID(int=15_020)

# One device. It reads one JSON command per line and answers each on one line.
DEVICE = """
import json, sys, time
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID
import httpx
from devices.hold.link import Link
from devices.hold.store import Store
path, key = sys.argv[1:]
store = Store.open(Path(path), bytes.fromhex(key))
for line in sys.stdin:
    ask = json.loads(line)
    loop = UUID(ask["loop"])
    if "value" in ask:
        saved = store.record(loop, "tds", ask["value"], "ppm", datetime.now(UTC), None,
                             UUID("PERSON"))
        print(json.dumps(saved.judgement), flush=True)
        continue
    with httpx.Client(base_url=ask["server"], timeout=5, trust_env=False) as http:
        answer = getattr(Link(store, http), ask["ask"])(loop)
    allowed = store.may_start(loop, answer, now=datetime.now(UTC), clock=time.monotonic())
    print(json.dumps([answer and answer.readiness, allowed]), flush=True)
""".replace("PERSON", str(PRIMARY.principal_id))


class Device:
    def __init__(self, path: Path, key: bytes) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-c", DEVICE, str(path), key.hex()],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )

    def ask(self, **request: Any) -> Any:
        assert self.process.stdin and self.process.stdout
        self.process.stdin.write(json.dumps(request, default=str) + "\n")
        self.process.stdin.flush()
        return json.loads(self.process.stdout.readline())

    def kill(self) -> None:
        self.process.kill()
        self.process.communicate()


def migrate(owner: URL) -> URL:
    """Create the synthetic tenants and a login without ownership."""
    password = secrets.token_hex(24)
    os.environ["DATABASE_URL"] = owner.render_as_string(hide_password=False)
    config = Config(str(ROOT / "alembic.ini"))
    admin = create_engine(owner)
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "CREATE ROLE scope_reader LOGIN NOSUPERUSER NOBYPASSRLS"
            f" PASSWORD '{password}'"
        )
    command.upgrade(config, "0003")
    with admin.begin() as conn:
        identity.seed(conn)
    command.upgrade(config, "head")
    seed(admin)
    with admin.begin() as conn:
        conn.exec_driver_sql("GRANT SELECT ON asset_fault, sync_device TO scope_reader")
        # A roster import looks for walk-ins that a booking may stand for.
        conn.exec_driver_sql(
            "GRANT SELECT, INSERT ON walk_in, booking_match, match_decision"
            " TO scope_reader"
        )
    admin.dispose()
    return owner.set(username="scope_reader", password=password)


def serve(access: Access, binding: Binding) -> tuple[uvicorn.Server, str]:
    def person(request: Request) -> tuple[str, Binding]:
        return binding.subject, binding

    app = FastAPI()
    app.add_exception_handler(Refused, refused)
    app.include_router(session_router(access, person, person, blocks=blocks))
    app.include_router(loop_router(access, person))
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    )
    threading.Thread(target=server.run, daemon=True).start()
    deadline = time.monotonic() + 15
    while not server.started:
        assert time.monotonic() < deadline, "The test server did not start"
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    return server, f"http://127.0.0.1:{port}"


def verify(owner: URL) -> None:
    runtime = create_engine(migrate(owner), pool_size=5, max_overflow=0)
    admin = create_engine(owner)
    binding = Binding(subject=str(PRIMARY.principal_id), role="capture", scope=PRIMARY)
    access = Access(
        runtime, "demo", (binding,), FixedRoles(), patients=PatientKeys(synthetic=True)
    )
    server, online = serve(access, binding)
    devices: list[Device] = []
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            drill(admin, access, binding, online, Path(folder), devices)
    finally:
        for device in devices:
            device.kill()
        server.should_exit = True
        runtime.dispose()
        admin.dispose()
    print("Verified two devices through a crash, lost contact, a hold and a release.")


def drill(
    admin: Engine,
    access: Access,
    binding: Binding,
    online: str,
    folder: Path,
    devices: list[Device],
) -> None:
    content = HEADER + b"".join(
        f"DRILL-{n},{SITE},{DAY},AM,DRILL-PT-{n},HD,PAYER\n".encode() for n in range(9)
    )
    commit_roster(
        access, binding.subject, binding, uuid4(), content,
        sha256(content).hexdigest(), DAY, datetime.now(UTC),
    )  # fmt: skip
    drafts = iter(
        read_roster(access, binding.subject, binding, DAY, None, None, 100).sessions
    )

    def server_start(
        loop: UUID = LOOP, station: UUID = STATION, version: int = 1
    ) -> str:
        draft = next(drafts)
        try:
            start_session(
                access, binding.subject, binding, uuid4(), draft.session_id,
                draft.version,
                StartRequest(
                    occurred_at=datetime.now(UTC), station_id=station, loop_id=loop,
                    loop_version=version, patient_confirmed=True,
                ),
            )  # fmt: skip
        except Refused as error:
            return error.code
        return "started"

    def owner_sql(sql: str, *params: object) -> None:
        with admin.begin() as conn:
            assert conn.exec_driver_sql(sql, params).rowcount == 1

    keys = [secrets.token_bytes(32) for _ in range(2)]
    paths = [folder / f"device-{n}.db" for n in range(2)]
    centre = Centre(*OWNER)
    proofs = []
    for path, key, name in zip(paths, keys, (WRITER, uuid4()), strict=True):
        with Store.create(path, key, name, centre) as store:
            proofs.append(store.proof_hash)
            store.set_policy(
                Policy("lab-1", "tds", "ppm", "50", datetime.now(UTC) + timedelta(1))
            )

    def switch_on(n: int) -> Device:
        devices.append(Device(paths[n], keys[n]))
        return devices[-1]

    owner_sql(
        """INSERT INTO writer_contact
               (operator_id,site_id,entity_id,loop_id,device_id,proof_hash)
           VALUES (%s,%s,%s,%s,%s,%s)""",
        *OWNER, LOOP, WRITER, proofs[0],
    )  # fmt: skip
    writer, screen = switch_on(0), switch_on(1)
    here = {"loop": LOOP, "server": online}
    cut = {**here, "server": OFFLINE}

    assert screen.ask(ask="look", **here) == ["unknown", False]
    assert writer.ask(ask="report", **here) == ["released", True]
    reported = time.monotonic()
    assert screen.ask(ask="look", **here) == ["released", True]
    assert server_start() == "started"

    # The writer loses its connection, reads over the limit and crashes.
    assert writer.ask(ask="report", **cut) == [None, False]
    assert writer.ask(loop=LOOP, value="61") == "over"
    writer.kill()
    writer = switch_on(0)
    assert writer.ask(ask="report", **cut) == [None, False]
    # A normal reading afterwards changes nothing, and nor does the other screen.
    assert writer.ask(loop=LOOP, value="12") == "normal"
    assert writer.ask(ask="report", **cut) == [None, False]
    assert screen.ask(ask="look", **cut) == [None, False]

    # The server cannot know about the hold, but it stops when the lease ends.
    time.sleep(max(0.0, reported + 31 - time.monotonic()))
    assert screen.ask(ask="look", **here) == ["unknown", False]
    assert server_start() == "release_unknown"
    # A loop without a doubt carries on, on the server and on both devices.
    for device in (writer, screen):
        assert device.ask(ask="look", loop=OTHER_LOOP, server=online) == [
            "released",
            True,
        ]
    assert server_start(OTHER_LOOP, OTHER_STATION) == "started"

    # Back online, the hold reaches the server. All three keep refusing.
    assert writer.ask(ask="report", **here) == ["held", False]
    assert writer.ask(loop=LOOP, value="12") == "normal"
    assert writer.ask(ask="report", **here) == ["held", False]
    assert screen.ask(ask="look", **here) == ["held", False]
    assert server_start() == "release_held"
    with admin.connect() as conn:
        (hold,) = conn.exec_driver_sql("SELECT id FROM loop_hold").one()
    with Store.open(paths[0], keys[0]) as store:
        assert store.shown_holds(LOOP) == (hold,)

    # Somebody else releases the loop, on a reading taken after the hold.
    release(admin, access, binding)
    # The device itself waits until the server names the release.
    assert writer.ask(ask="look", **here)[1] is False
    assert writer.ask(ask="report", **here) == ["released", True]
    assert screen.ask(ask="look", **here) == ["released", True]
    # The release made a new version, so an old screen has to refresh first.
    assert server_start() == "release_stale"
    assert server_start(version=2) == "started"


def release(admin: Engine, access: Access, nurse: Binding) -> None:
    releases.seed(admin)
    with admin.begin() as conn:
        for sql in (
            """INSERT INTO asset_meter VALUES (%s,%s,%s,DEFAULT,%s,%s,'loop',%s,'tds',
                   'ppm',1,false)""",
            "INSERT INTO loop_policy VALUES (%s,%s,%s,DEFAULT,%s,%s,1,60)",
        ):
            given = (METER, LOOP, LOOP) if "asset_meter" in sql else (METER, LOOP)
            conn.exec_driver_sql(sql, (*OWNER, *given))
        conn.exec_driver_sql(
            "INSERT INTO loop_check VALUES (%s,%s,%s,DEFAULT,%s,1,'tds','ppm',50,30)",
            (*OWNER, LOOP),
        )
    lead = replace(PRIMARY, principal_id=BLAIR, assignment_id=releases.LEAD)
    decider = Binding(subject=str(BLAIR), role="release", scope=lead)
    both = replace(access, bindings=(nurse, decider))
    # As if it was opened some minutes ago, because the next reading has to be later.
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            "UPDATE loop_hold SET opened_at=opened_at-interval '3 minutes'"
            " WHERE loop_id=%s",
            (LOOP,),
        )
    last = read_loop(both, nurse.subject, nurse, LOOP).last_hold_id
    assert last is not None
    reading = record_reading(
        both, nurse.subject, nurse, uuid4(),
        ReadingRequest(
            meter_id=METER, value="12", unit="ppm", captured_at=datetime.now(UTC),
            known_holds=(last,),
        ),
    ).result.reading_id  # fmt: skip
    with scoped_transaction(access.engine, lead) as conn:
        proof = issue_proof(
            conn, lead, "loop.release", f"loop/{LOOP}",
            Evidence("mfa", datetime.now(UTC)),
        )  # fmt: skip
    release_loop(
        both, decider.subject, decider, uuid4(), LOOP, 1,
        ReleaseRequest(
            released_at=datetime.now(UTC), policy_revision=1, readings=(reading,),
            proof_id=proof.proof_id, reason="lab_check",
        ),
    )  # fmt: skip
