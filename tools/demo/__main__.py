"""Serve the demonstration, or show the second factor of one of its people.

python -m tools.demo serve
python -m tools.demo public
python -m tools.demo code approver
"""

import argparse
import hmac
import json
import os
import secrets
import struct
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from tools.demo.build import (
    BILLS,
    OPERATOR,
    POLICY,
    TERMS,
    ZONE,
    build,
    cameras,
    scheme,
)
from tools.demo.people import BY_LOGIN, CENTRES, ISSUER, ORIGIN, PEOPLE, PUBLIC

ROLE = "demo_app"


def code(secret: str, at: float) -> str:
    """A time-based code with SHA-1, six digits and 30 seconds (RFC 6238)."""
    mark = hmac.digest(secret.encode(), struct.pack(">Q", int(at) // 30), "sha1")
    start = mark[-1] & 15
    number: int = struct.unpack(">I", mark[start : start + 4])[0] & 0x7FFFFFFF
    return f"{number % 1_000_000:06d}"


def say(line: str) -> None:
    print(line, flush=True)


def until_reset(now: datetime) -> float:
    """Seconds until five past midnight at the centres."""
    local = now.astimezone(ZoneInfo(ZONE))
    reset = local.replace(hour=0, minute=5, second=0, microsecond=0)
    if reset <= local:
        reset += timedelta(days=1)
    return (reset - local).total_seconds()


def empty() -> None:
    """Throw away all that visitors did. Only the made-up database has this name."""
    url = make_url(os.environ["DATABASE_URL"])
    if url.database != "di_care_demo" or not PUBLIC:
        raise SystemExit("Only the public demonstration is emptied")
    server = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    for attempt in range(60):
        try:
            with server.connect() as conn:
                conn.exec_driver_sql(
                    "DROP DATABASE IF EXISTS di_care_demo WITH (FORCE)"
                )
                conn.exec_driver_sql("CREATE DATABASE di_care_demo")
            break
        except OperationalError:
            if attempt == 59:
                raise
            time.sleep(2)
    server.dispose()


def serve() -> None:
    import uvicorn
    from alembic import command
    from alembic.config import Config

    url = make_url(os.environ["DATABASE_URL"])
    if url.database != "di_care_demo":
        raise SystemExit("The demonstration needs its own database, di_care_demo")
    command.upgrade(Config("alembic.ini"), "head")
    admin = create_engine(url)
    password = secrets.token_hex(24)
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        if not run("SELECT EXISTS (SELECT FROM pg_roles WHERE rolname = %s)",
                   (ROLE,)).scalar_one():  # fmt: skip
            run(f"CREATE ROLE {ROLE} LOGIN")
        # Hexadecimal digits only, so there is nothing to escape.
        run(f"ALTER ROLE {ROLE} PASSWORD '{password}'")
        ready = run("SELECT EXISTS (SELECT FROM briefing)").scalar_one()
        started = run("SELECT EXISTS (SELECT FROM operator)").scalar_one()
    if started and not ready:
        raise SystemExit("An earlier start stopped half way. Remove its volume.")
    runtime = url.set(username=ROLE, password=password)
    if not ready:
        say("Making five centres. This takes a few minutes.")
        build(admin, create_engine(runtime, pool_size=8), ROLE, say)
    with admin.connect() as conn:
        day = conn.exec_driver_sql("SELECT max(created_at) FROM briefing").scalar_one()
    zone = ZoneInfo(ZONE)
    if day.astimezone(zone).date() != datetime.now(UTC).astimezone(zone).date():
        say(
            f"This data was made for {day.astimezone(zone):%Y-%m-%d}. Start anew for today."
        )
    settings = Path("/tmp/di-care-demo.json")
    settings.write_text(
        json.dumps(
            dict(
                origin=ORIGIN, issuer=ISSUER, client_id="di-care-local",
                local_demo=not PUBLIC, public_demo=bool(PUBLIC), assignments="database", step_up=dict(acr="mfa"),
                variance=[
                    dict(POLICY.model_dump(mode="json"), operator_id=str(OPERATOR),
                         site_id=str(centre.id), entity_id=str(centre.entity))
                    for centre in CENTRES
                ],
                billing=[term.model_dump(mode="json") for term in TERMS],
                expenses=BILLS.model_dump(mode="json"),
                scheme=scheme().model_dump(mode="json"), assist="stand_in",
                free_gemini=None if PUBLIC
                else dict(key_file="/run/di-care-demo/gemini-key.txt"),
                cameras=[camera.model_dump(mode="json") for camera in cameras()],
            )
        ),
        encoding="utf-8",
    )  # fmt: skip
    os.environ["DI_CARE_IDENTITY_CONFIG"] = str(settings)
    os.environ["IDENTITY_DATABASE_URL"] = runtime.render_as_string(hide_password=False)
    say(f"Open {ORIGIN}. Logins: {', '.join(person.login for person in PEOPLE)}.")
    if not PUBLIC:
        uvicorn.run("app.main:app", host="127.0.0.1", port=8766, access_log=False)
        return
    server = uvicorn.Server(
        uvicorn.Config(
            "app.main:app", host="0.0.0.0", port=8766, access_log=False,
            timeout_graceful_shutdown=10,
        )
    )  # fmt: skip
    due = threading.Event()

    def reset() -> None:
        due.set()
        server.should_exit = True

    timer = threading.Timer(until_reset(datetime.now(UTC)), reset)
    timer.daemon = True
    timer.start()
    server.run()
    if due.is_set():
        say("A new day. Making the centres again.")
        os.execv(sys.executable, [sys.executable, "-m", "tools.demo", "public"])


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m tools.demo")
    steps = parser.add_subparsers(dest="step", required=True)
    steps.add_parser("serve")
    steps.add_parser("public")
    steps.add_parser("code").add_argument("login", choices=sorted(BY_LOGIN))
    given = parser.parse_args()
    if given.step == "serve":
        serve()
    elif given.step == "public":
        empty()
        serve()
    else:
        now = time.time()
        say(code(BY_LOGIN[given.login].otp, now))
        say(f"It works for {30 - int(now) % 30} more seconds.")


if __name__ == "__main__":
    main()
