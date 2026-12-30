"""Prove relationships and step-up with the real login and relationship services.

Run inside a disposable, migrated Compose stack, after the identity HTTP checks.
"""

import hmac
import json
import os
import secrets
import struct
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from threading import Thread
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit
from uuid import UUID, uuid4

import httpx
import uvicorn
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url

ACTION = {"action": "loop.release", "object_ref": "loop/1"}
FGA = "http://openfga:8080"
STEP_UP = "/api/v1/auth/step-up"


def one_time_code(offset: int = 0) -> str:
    counter = struct.pack(">Q", int(time.time()) // 30 + offset)
    digest = hmac.new(b"synthetic-otp-avery", counter, "sha1").digest()
    start = digest[-1] & 15
    number = struct.unpack(">I", digest[start : start + 4])[0] & 0x7FFFFFFF
    return f"{number % 10**6:06d}"


class Form(HTMLParser):
    action: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "form" and dict(attrs).get("action"):
            self.action = dict(attrs)["action"]


def provider_login(
    identity: dict[str, Any], location: str, name: str, code: str | None
) -> str | None:
    """Sign in at the provider. None means that it gave no answer to bring back."""

    cookies = identity["CookieJar"](
        policy=identity["DefaultCookiePolicy"](secure_protocols=("http",))
    )
    with httpx.Client(trust_env=False, cookies=cookies, timeout=15) as provider:
        page = provider.get(location)
        for data in (
            {"username": name + ".demo", "password": "demo-login-" + name},
            {"otp": code},
        ):
            form = Form()
            form.feed(page.text)
            if form.action is None or None in data.values():
                return None
            request = provider.build_request("POST", form.action, data=data)
            provider.cookies.set_cookie_header(request)
            page = provider.send(request)
            if page.is_redirect:
                return str(page.headers["location"])
    return None


@contextmanager
def served(app: Any) -> Iterator[None]:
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
        yield
    finally:
        server.should_exit = True
        thread.join(timeout=10)
    assert not thread.is_alive()


def main(
    identity: dict[str, Any],
    seeds: dict[str, Any],
    more: Callable[[Engine, Engine, Any, Callable[[], None]], None] | None = None,
) -> None:
    """`more` runs on the same database, with the same real services."""
    from alembic import command
    from alembic.config import Config

    from app.identity.access import Binding, FixedRoles
    from app.identity.oidc import Settings, StepUp
    from app.identity.relationships import RelationshipPolicy, connect
    from app.identity.routes import create_identity_app
    from app.identity.sync import SyncFailed, create_store, synchronize

    class Approver(FixedRoles):
        """No role may approve anything yet, so the proof brings its own."""

        def allows(self, binding: Binding, action: str) -> bool:
            return action == ACTION["action"] or super().allows(binding, action)

    source = make_url(os.environ["DATABASE_URL"])
    assert source.host == "postgres" and source.database == "di_care"
    with create_engine(source, isolation_level="AUTOCOMMIT").connect() as conn:
        conn.exec_driver_sql("CREATE DATABASE grants_http")
    url = source.set(database="grants_http")
    os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
    command.upgrade(Config("alembic.ini"), "head")
    admin = create_engine(url)
    password = secrets.token_hex(24)
    with admin.begin() as conn:
        seeds["seed"](conn)
        conn.exec_driver_sql("UPDATE principal SET issuer = %s", (identity["ISSUER"],))
        conn.exec_driver_sql("""
            INSERT INTO cover_grant (operator_id, assignment_id, delegate_id, starts_at, ends_at)
            SELECT operator_id, id, principal_id, starts_at, expires_at
            FROM assignment WHERE delegated_from IS NOT NULL;
            GRANT EXECUTE ON FUNCTION public.policy_synced(text, text) TO scope_reader;
            GRANT SELECT, INSERT, UPDATE (consumed_event) ON step_up_proof TO scope_reader;
            GRANT INSERT ON public.read_audit TO scope_reader;
        """)
        conn.exec_driver_sql(
            f"CREATE ROLE grants_http LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '{password}' IN ROLE scope_reader"
        )
    runtime = create_engine(url.set(username="grants_http", password=password))
    scopes = [seeds[name] for name in ("PRIMARY", "SITE_ONLY", "SECOND", "COVER")]
    client = connect(timeout=10)
    relationships = create_store(client, FGA, "di-care-grants-proof")
    settings = Settings(
        origin=identity["ORIGIN"],
        issuer=identity["ISSUER"],
        client_id="di-care-local",
        local_demo=True,
        bindings=tuple(
            Binding(subject=str(s.principal_id), role="capture", scope=s)
            for s in scopes
        ),
        relationships=relationships,
        step_up=StepUp(acr="mfa"),
    )

    def sync() -> None:
        assert synchronize(admin, client, relationships) == 0

    def operator_sync() -> str:
        """The documented command, with the settings that operators write."""
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "identity.json"
            config.write_text(settings.model_dump_json(), encoding="utf-8")
            return subprocess.run(
                [sys.executable, "-m", "app.identity.sync"],
                env={**os.environ, "DI_CARE_IDENTITY_CONFIG": str(config)},
                check=True,
                capture_output=True,
                text=True,
            ).stdout

    try:
        policy = RelationshipPolicy(relationships, roles=Approver())
        with (
            served(create_identity_app(settings, runtime, policy)),
            browser(identity) as nurse,
            browser(identity) as cover,
        ):
            exercise(identity, admin, client, settings, sync, nurse, cover)
        reader, decider = release_people(identity, admin)
        people = settings.model_copy(update={"bindings": (reader, decider)})
        sync()
        # The shipped roles, confirmed by the service. Nothing is added here.
        with (
            served(create_identity_app(people, runtime)),
            browser(identity) as nurse,
            browser(identity) as lead,
        ):
            release_journey(identity, nurse, lead, admin)
        if more is not None:
            more(admin, runtime, settings, sync)
        assert operator_sync() == "Relationships match the assignments.\n"
        # The wrong, empty database must not wipe the store.
        empty = create_engine(source)
        try:
            synchronize(empty, client, relationships)
        except SyncFailed as error:
            assert "Nothing was changed" in str(error)
        else:
            raise AssertionError("An empty database emptied the store")
        finally:
            empty.dispose()
        kept = client.post(f"{FGA}/stores/{relationships.store}/read", json={})
        assert len(kept.json()["tuples"]) > 0
        # The same installation without its relationship service.
        lost = settings.model_copy(
            update={
                "relationships": relationships.model_copy(
                    update={"url": "http://127.0.0.1:9"}
                )
            }
        )
        with served(create_identity_app(lost, runtime)), browser(identity) as nurse:
            answer = returned(identity, nurse, "avery")
            assert (answer.status_code, answer.json()["code"]) == (
                503,
                "identity_unavailable",
            )
            assert nurse.get("/api/v1/me/contexts").status_code == 401
    finally:
        # The demo seed owns the only other store and expects no second one.
        client.delete(f"{FGA}/stores/{relationships.store}").raise_for_status()
        client.close()
        runtime.dispose()
        admin.dispose()
    print(
        "Verified relationships, cover, step-up and outage with real login and OpenFGA."
    )


def browser(identity: dict[str, Any]) -> httpx.Client:
    origin = identity["ORIGIN"]
    return httpx.Client(
        base_url=origin, headers={"Origin": origin}, trust_env=False, timeout=20
    )


def returned(identity: dict[str, Any], page: httpx.Client, name: str) -> httpx.Response:
    start = page.post("/api/v1/auth/login")
    assert start.status_code == 303
    back = provider_login(identity, start.headers["location"], name, None)
    assert back is not None
    return page.get(back)


def exercise(
    identity: dict[str, Any],
    admin: Engine,
    client: httpx.Client,
    settings: Any,
    sync: Any,
    nurse: httpx.Client,
    cover: httpx.Client,
) -> None:
    primary, site_only = identity["PRIMARY"], identity["SITE_ONLY"]
    a, grant, y = identity["A"], identity["GRANT"], identity["Y"]
    read = identity["read"]
    store = f"{FGA}/stores/{settings.relationships.store}"
    user = f"user:{a}/{identity['AVERY']}"
    target = f"scope:{a}/{primary['site_id']}/{primary['entity_id']}"

    def change(sql: str, *params: object) -> None:
        with admin.begin() as conn:
            assert conn.exec_driver_sql(sql, params).rowcount == 1

    def choose(page: httpx.Client, context: dict[str, Any]) -> int:
        result = page.post("/api/v1/me/context", json=context)
        if result.status_code == 200:
            page.headers["x-csrf-token"] = result.json()["csrf"]
        return result.status_code

    def proofs() -> list[Any]:
        with admin.connect() as conn:
            return list(
                conn.exec_driver_sql(
                    "SELECT id::text, action, object_ref, acr, actor_id::text,"
                    " assignment_id::text FROM step_up_proof"
                ).all()
            )

    # Approved in the database, but not confirmed by the service yet.
    assert returned(identity, nurse, "avery").status_code == 403
    sync()
    login = returned(identity, nurse, "avery")
    assert login.status_code == 200, login.text
    nurse.headers["x-csrf-token"] = login.json()["csrf"]
    assert nurse.get("/api/v1/me/contexts").json() == [primary, site_only]
    for foreign in (
        {**primary, "operator_id": identity["B"]},
        {**primary, "site_id": identity["OTHER"]},
        {**primary, "entity_id": y},
    ):
        assert choose(nurse, foreign) == 403
    assert choose(nurse, primary) == 200 and read(nurse).status_code == 200

    # The delegate works only while the cover lasts.
    login = returned(identity, cover, "blair")
    cover.headers["x-csrf-token"] = login.json()["csrf"]
    assert choose(cover, primary) == 200 and read(cover).status_code == 200
    change(
        "UPDATE cover_grant SET revoked_at = now() WHERE operator_id = %s"
        " AND assignment_id = %s",
        a, str(settings.bindings[3].scope.assignment_id),
    )  # fmt: skip
    assert read(cover).status_code == 403 and choose(cover, primary) == 403
    assert choose(cover, identity["SECOND"]) == 200

    # A relationship removed at the service counts at once. A sync restores it.
    body = {
        "authorization_model_id": settings.relationships.model,
        "deletes": {
            "tuple_keys": [{"user": user, "relation": "capture", "object": target}]
        },
    }
    client.post(store + "/write", json=body).raise_for_status()
    assert read(nurse).status_code == 403
    sync()
    assert read(nurse).status_code == 200
    # So does a change of the assignment, until it is synced again.
    for role, allowed in (("billing", False), ("capture", True)):
        change(
            "UPDATE assignment SET relation = %s WHERE operator_id = %s AND id = %s",
            role, a, grant,
        )  # fmt: skip
        assert read(nurse).status_code == 403
        sync()
        assert (read(nurse).status_code == 200) is allowed

    # A password alone never approves, not even when the request is weakened.
    asked = nurse.post(STEP_UP, json=ACTION)
    assert asked.status_code == 200, asked.text
    address = urlsplit(asked.json()["location"])
    weaker = [(k, v) for k, v in parse_qsl(address.query) if k != "claims"]
    back = provider_login(
        identity, address._replace(query=urlencode(weaker)).geturl(), "avery", None
    )
    assert back is not None
    answer = nurse.get(back)
    assert (answer.status_code, answer.json()["code"]) == (403, "step_up_required")
    location = nurse.post(STEP_UP, json=ACTION).json()["location"]
    assert provider_login(identity, location, "avery", "000000") is None
    assert choose(cover, identity["SECOND"]) == 200
    location = cover.post(STEP_UP, json=ACTION).json()["location"]
    assert provider_login(identity, location, "blair", "000000") is None, (
        "a person without a second factor cannot enrol one here"
    )
    assert proofs() == []

    location = nurse.post(STEP_UP, json=ACTION).json()["location"]
    back = provider_login(identity, location, "avery", one_time_code())
    assert back is not None
    assert cover.get(back).status_code == 401, "the answer belongs to another session"
    answer = nurse.get(back)
    assert answer.status_code == 200, answer.text
    assert proofs() == [
        (
            answer.json()["proof_id"], ACTION["action"], ACTION["object_ref"], "mfa",
            identity["AVERY"], grant,
        )
    ]  # fmt: skip
    assert read(nurse).status_code == 200, "the session goes on"
    assert nurse.get(back).status_code == 401 and len(proofs()) == 1

    # No approval route exists before the workflows that need one.
    for route in ("/api/v1/approvals", "/api/v1/clearance"):
        assert nurse.post(route, json={}).status_code == 404
    assert json.loads(nurse.get("/api/v1/me").text)["context"] == primary


LOOP, STATION, TDS = (str(UUID(int=i)) for i in (17_001, 17_002, 17_003))


def release_people(identity: dict[str, Any], admin: Engine) -> tuple[Any, Any]:
    """Blair reads and Avery decides. Only Avery has a second factor."""
    from app.identity.access import Binding
    from app.identity.scope import Scope

    a, site, y = (UUID(str(identity[name])) for name in ("A", "SITE", "Y"))
    found = []
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("""
            GRANT SELECT, INSERT ON public.command_receipt, public.loop_hold,
                public.asset_reading TO scope_reader;
            GRANT INSERT ON public.event_audit, public.event_outbox TO scope_reader;
            GRANT SELECT, UPDATE (operator_id)
                ON public.centre_loop, public.centre_station TO scope_reader;
            GRANT SELECT ON public.writer_contact, public.asset_fault, public.asset_meter,
                public.loop_policy, public.loop_check, public.release_evidence,
                public.release_check TO scope_reader;
            GRANT EXECUTE ON FUNCTION public.release_loop(uuid, uuid, bigint, integer,
                uuid[], uuid, text) TO scope_reader;
        """)
        for number, name, role in (
            (17_010, "BLAIR", "capture"),
            (17_011, "AVERY", "release"),
        ):
            person, grant = UUID(str(identity[name])), UUID(int=number)
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (a, grant, person, site, y, role),
            )
            scope = Scope(a, person, site, y, grant)
            found.append(Binding(subject=str(person), role=role, scope=scope))
        owner = (a, site, y)
        run(
            """INSERT INTO centre_loop (operator_id,site_id,entity_id,loop_id,version)
               VALUES (%s,%s,%s,%s,1)""",
            (*owner, LOOP),
        )
        run(
            """INSERT INTO centre_station (operator_id,site_id,entity_id,station_id,loop_id)
               VALUES (%s,%s,%s,%s,%s)""",
            (*owner, STATION, LOOP),
        )
        run(
            """INSERT INTO asset_meter VALUES (%s,%s,%s,DEFAULT,%s,%s,'loop',%s,'tds',
                   'ppm',1,false)""",
            (*owner, TDS, LOOP, LOOP),
        )
        run(
            "INSERT INTO loop_policy VALUES (%s,%s,%s,DEFAULT,%s,%s,1,60)",
            (*owner, UUID(int=17_020), LOOP),
        )
        run(
            "INSERT INTO loop_check VALUES (%s,%s,%s,DEFAULT,%s,1,'tds','ppm',50,30)",
            (*owner, LOOP),
        )
    return found[0], found[1]


def release_journey(
    identity: dict[str, Any], nurse: httpx.Client, lead: httpx.Client, admin: Engine
) -> None:
    context = {**identity["PRIMARY"], "entity_id": identity["Y"]}
    for page, name in ((nurse, "blair"), (lead, "avery")):
        login = returned(identity, page, name)
        assert login.status_code == 200, login.text
        page.headers["x-csrf-token"] = login.json()["csrf"]
        chosen = page.post("/api/v1/me/context", json=context)
        assert chosen.status_code == 200, chosen.text
        page.headers["x-csrf-token"] = chosen.json()["csrf"]

    def send(
        page: httpx.Client, path: str, body: dict[str, Any], key: str | None = None
    ) -> httpx.Response:
        headers = {"Idempotency-Key": key or str(uuid4()), "If-Match": '"1"'}
        return page.post("/api/v1/" + path, json=body, headers=headers)

    def read(value: str) -> dict[str, Any]:
        moment = datetime.now(UTC).isoformat()
        # The nurse would also need the patients here, and this role has no grant for them.
        last = lead.get(f"/api/v1/loops/{LOOP}").json().get("last_hold_id")
        body: dict[str, Any] = {
            "meter_id": TDS, "value": value, "unit": "ppm", "captured_at": moment,
        }  # fmt: skip
        if last:
            body["known_holds"] = [last]
        answer = send(nurse, "readings", body)
        assert answer.status_code == 201, answer.text
        return dict(answer.json())

    def state(page: httpx.Client) -> str:
        (station,) = page.get("/api/v1/stations").json()["stations"]
        assert station["out_of_service"] is False
        return str(station["readiness"])

    # A loop that nobody released yet is unknown. A high reading holds it.
    assert state(nurse) == "unknown"
    assert read("61")["held"] is True and state(nurse) == "held"
    # As if it was read some minutes ago, because the next one has to be later.
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            "UPDATE loop_hold SET opened_at=opened_at-interval '3 minutes'"
            " WHERE loop_id=%s",
            (LOOP,),
        )
    good = read("12")
    assert (good["held"], good["review"], state(lead)) == (False, None, "held")
    view = lead.get(f"/api/v1/loops/{LOOP}").json()
    assert view["checks"][0]["reading_id"] == good["reading_id"]
    decision = {
        "released_at": datetime.now(UTC).isoformat(),
        "policy_revision": view["policy_revision"],
        "readings": [good["reading_id"]],
        "proof_id": str(uuid4()),
        "reason": "lab_check",
    }
    path = f"loops/{LOOP}/release"
    ask = {"action": "loop.release", "object_ref": f"loop/{LOOP}"}
    # Reading and deciding stay apart, in both directions.
    assert send(nurse, path, decision).status_code == 403
    assert nurse.post(STEP_UP, json=ask).status_code == 403
    moment = datetime.now(UTC).isoformat()
    valid = {"meter_id": TDS, "value": "12", "unit": "ppm", "captured_at": moment}
    assert send(lead, "readings", valid).status_code == 403
    refusal = send(lead, path, decision)
    assert (refusal.status_code, refusal.json()["code"]) == (403, "step_up_required")
    location = lead.post(STEP_UP, json=ask).json()["location"]
    # The provider accepts each code once, so take the next one.
    back = provider_login(identity, location, "avery", one_time_code(1))
    assert back is not None
    proof = lead.get(back)
    assert proof.status_code == 200, proof.text
    decision["proof_id"] = proof.json()["proof_id"]
    key = str(uuid4())
    released = send(lead, path, decision, key)
    assert (released.status_code, released.json()["loop_version"]) == (201, 2), (
        released.text
    )
    again = send(lead, path, decision, key)
    assert (again.status_code, again.json()) == (200, released.json())
    assert state(nurse) == state(lead) == "released"
    assert send(lead, path, decision).json()["code"] == "step_up_required"
    print("Verified a loop release with a real second factor over HTTP.")
