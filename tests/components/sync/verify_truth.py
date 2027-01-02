"""Prove what a later review of access, offline devices and disputes asked for."""

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from functools import partial
from hashlib import sha256
from time import monotonic, sleep
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine, text

from app.centre.readings.contracts import ReadingRequest
from app.centre.readings.service import record_reading
from app.identity.access import Access, Binding, FixedRoles
from app.identity.relationships import Relationships
from app.identity.scope import Scope, scoped_transaction
from app.identity.sync import synchronize
from app.jobs.service import LostLease, finish_job, take_job
from app.patients.keys import PatientKeys
from app.sessions.contracts import StartRequest, UndeliveredRequest
from app.sessions.lifecycle import Refused
from app.sessions.service import (
    UnscannedStock,
    commit_roster,
    read_roster,
    record_undelivered,
    start_session,
)
from app.stock.catalogue.service import Catalogue
from app.stock.conflicts.service import read_disputes
from app.stock.issue.service import read_serial
from app.sync import service
from app.sync.contracts import DeviceRequest, EventResult, RevokeRequest, SyncRequest
from app.sync.service import (
    enrol_device,
    read_copy,
    read_quarantine,
    revoke_device,
    sync,
)
from tools.ci.services.identity import AVERY, BLAIR, PRIMARY, REGION, X, denied

OPERATOR = PRIMARY.operator_id
PLACE = UUID(int=190_900)
LOOP, STATION, RECIPE, METER, DIALYZER, TUBING, UNITS, TUBES = (
    UUID(int=190_901 + n) for n in range(8)
)
# One role each here, because an account with two gets none of them.
DREW, ELLIS = UUID(int=190_990), UUID(int=190_991)
ONE, LOST = UUID(int=190_920), UUID(int=190_921)
SECRETS = {ONE: "1" * 64, LOST: "2" * 64}
HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
WAITING = """SELECT count(*) FROM pg_stat_activity
    WHERE datname = current_database() AND wait_event_type = 'Lock'"""


def now() -> datetime:
    return datetime.now(UTC)


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def scope(person: UUID, grant: int) -> Scope:
    return Scope(OPERATOR, person, PLACE, X, UUID(int=190_930 + grant))


GRANTS = {
    "avery": (AVERY, "capture", 0),
    "blair": (BLAIR, "capture", 1),
    "lead": (DREW, "manager", 2),
    "stores": (ELLIS, "warehouse", 3),
}


def seed(admin: Engine, runtime: Engine) -> None:
    owner = (OPERATOR, PLACE, X)
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        for person in (DREW, ELLIS):
            run(
                "INSERT INTO principal (operator_id,id,issuer,subject)"
                " VALUES (%s,%s,'demo',%s)",
                (OPERATOR, person, str(person)),
            )
        run(
            "INSERT INTO site VALUES (%s,%s,%s,%s,'UTC')",
            (OPERATOR, PLACE, REGION, str(PLACE)),
        )
        run("INSERT INTO site_entity VALUES (%s,%s,%s)", owner)
        for person, role, grant in GRANTS.values():
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (OPERATOR, UUID(int=190_930 + grant), person, PLACE, X, role),
            )
        run(
            """INSERT INTO centre_loop (operator_id,site_id,entity_id,loop_id,version,
               status,policy_id,released_at,release_until,confirmed_version,
               confirmed_at,confirmed_until)
               VALUES (%s,%s,%s,%s,1,'released',%s,now(),now()+interval '1 hour',
                       1,now(),now()+interval '1 hour')""",
            (*owner, LOOP, uuid4()),
        )
        run(
            """INSERT INTO centre_station (operator_id,site_id,entity_id,station_id,loop_id)
               VALUES (%s,%s,%s,%s,%s)""",
            (*owner, STATION, LOOP),
        )
        run(
            """INSERT INTO asset_meter VALUES (%s,%s,%s,DEFAULT,%s,%s,'loop',%s,'tds',
                   'ppm',1,false)""",
            (*owner, METER, LOOP, LOOP),
        )
    stores = scope(ELLIS, 3)
    catalogue = Catalogue(runtime)
    for n, (item, lot) in enumerate(((DIALYZER, UNITS), (TUBING, TUBES))):
        base = 190_940 + n * 10
        catalogue.add_item(stores, item, f"LATER-{n}", "each")
        catalogue.add_conversion(stores, UUID(int=base), item, 1, "each", "1")
        catalogue.receive(
            stores, UUID(int=base + 1), "supplier", f"LATER-GRN-{n}",
            UUID(int=base + 2), item, UUID(int=base), "50", lot, f"LATER-{n}",
            date(2099, 1, 1), UUID(int=base + 3),
        )  # fmt: skip
    catalogue.add_recipe(
        stores, RECIPE, "LATER-KIT", 1, [(UUID(int=190_960), TUBING, "1")]
    )
    for n in range(1, 7):
        catalogue.issue_label(
            stores, UUID(int=190_970 + n), f"later-{n}", "OPERATOR", 3,
            "WAREHOUSE", UNITS, UUID(int=190_943),
        )  # fmt: skip


def meets_wait(admin: Engine) -> None:
    deadline = monotonic() + 10
    while True:
        # Each look needs its own transaction. One transaction sees one state.
        with admin.connect() as conn:
            if conn.exec_driver_sql(WAITING).scalar_one():
                return
        assert monotonic() < deadline, "The expected lock wait never happened"
        sleep(0.02)


def role_rules(admin: Engine, runtime: Engine) -> None:
    """Access ends with the role and the relationship that it was decided for."""
    account, model = str(AVERY), "01JF000000000000000000MODEL"
    plain = Access(
        runtime,
        "demo",
        (),
        FixedRoles(),
        from_database=True,
        patients=PatientKeys(synthetic=True),
    )
    asked = Access(runtime, "demo", (), FixedRoles(), model, from_database=True)
    grant = UUID(int=190_930)

    def change(sql: str, *params: object) -> None:
        with admin.begin() as conn:
            conn.exec_driver_sql(sql, params)

    def mine(access: Access) -> Binding:
        (found,) = [b for b in access.held(account) if b.scope.assignment_id == grant]
        return found

    def works(binding: Binding) -> bool:
        try:
            with scoped_transaction(runtime, binding.scope) as conn:
                return conn.scalar(text("SELECT count(*) = 1 FROM public.site")) is True
        except PermissionError:
            return False

    before = mine(plain)
    assert works(before)
    with scoped_transaction(runtime, before.scope) as conn:
        assert conn.scalar(text("SELECT count(*) FROM public.site")) == 1
        change("UPDATE assignment SET relation='billing' WHERE id=%s", grant)
        # Already on the next statement of a command that runs.
        assert conn.scalar(text("SELECT count(*) FROM public.site")) == 0
    assert not works(before) and works(mine(plain))
    change("UPDATE assignment SET relation='capture' WHERE id=%s", grant)
    assert works(before)

    bound = mine(asked)
    assert not works(bound)
    change(
        """UPDATE policy_binding SET sync_state='synced', model_version=%s,
           synced_at=now() WHERE assignment_id=%s""",
        model, grant,
    )  # fmt: skip
    assert works(bound)
    change("UPDATE policy_binding SET sync_state='stale' WHERE assignment_id=%s", grant)
    assert not works(bound)


def publishing_rules(admin: Engine) -> None:
    """Somebody loses access while the relationship service is slow."""
    settings = Relationships(url="https://policy.example", store="S", model="M")
    kept: set[tuple[str, str, str]] = set()
    ended = UUID(int=190_930)
    calls: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path.endswith("/read"):
            rows = [
                {"key": dict(user=u, relation=r, object=o)} for u, r, o in sorted(kept)
            ]
            return httpx.Response(200, json={"tuples": rows, "continuation_token": ""})
        for kind, act in (("deletes", kept.discard), ("writes", kept.add)):
            for key in body.get(kind, {}).get("tuple_keys", ()):
                act((key["user"], key["relation"], key["object"]))
        if not calls:
            with admin.begin() as conn:
                # A second is plenty, unless the publishing holds the assignment.
                conn.exec_driver_sql("SET LOCAL lock_timeout = '1s'")
                conn.exec_driver_sql(
                    "UPDATE assignment SET revoked_at=now() WHERE id=%s", (ended,)
                )
        calls.append(request.url.path)
        return httpx.Response(200, json={})

    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        synchronize(admin, client, settings)
    with admin.begin() as conn:
        rows = conn.exec_driver_sql(
            """SELECT b.tuple_user, b.relation, b.tuple_ref, b.sync_state
               FROM policy_binding b WHERE b.assignment_id = %s""",
            (ended,),
        ).one()
        conn.exec_driver_sql(
            "UPDATE assignment SET revoked_at=NULL WHERE id=%s", (ended,)
        )
    assert rows.sync_state == "stale" and tuple(rows)[:3] not in kept, rows
    assert kept


def guessable_proof(admin: Engine, runtime: Engine) -> None:
    """The database keeps no secret that can be guessed, even on the first look."""
    person, role, grant = GRANTS["avery"]
    binding = Binding(subject=str(person), role=role, scope=scope(person, grant))
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            "UPDATE sync_device SET proof_hash = NULL WHERE device_id = %s", (ONE,)
        )
    with scoped_transaction(runtime, binding.scope) as conn:
        kept = conn.scalar(
            text("SELECT public.device_proven(:device, :proof)"),
            {"device": ONE, "proof": "short"},
        )
    assert kept is False
    with admin.connect() as conn:
        stored = conn.exec_driver_sql(
            "SELECT proof_hash FROM sync_device WHERE device_id = %s", (ONE,)
        ).scalar()
    assert stored is None
    with scoped_transaction(runtime, binding.scope) as conn:
        kept = conn.scalar(
            text("SELECT public.device_proven(:device, :proof)"),
            {"device": ONE, "proof": SECRETS[ONE]},
        )
    assert kept is True


def verify(admin: Engine, runtime: Engine) -> None:
    seed(admin, runtime)
    role_rules(admin, runtime)
    publishing_rules(admin)
    people = {
        name: Binding(subject=str(person), role=role, scope=scope(person, grant))
        for name, (person, role, grant) in GRANTS.items()
    }

    def by(name: str) -> tuple[Access, str, Binding]:
        who = people[name]
        return (
            Access(
                runtime,
                "demo",
                (who,),
                FixedRoles(),
                patients=PatientKeys(synthetic=True),
            ),
            who.subject,
            who,
        )

    today = now().date()
    content = (
        HEADER
        + "".join(f"L{n},{PLACE},{today},AM,L{n},HD,PAYER\n" for n in range(1, 6))
    ).encode()
    digest = sha256(content).hexdigest()
    commit_roster(*by("avery"), uuid4(), content, digest, today, now())
    views = {v.source_booking_id: v for v in read_roster(*by("avery"), today).sessions}
    ids = {name: view.session_id for name, view in views.items()}

    def begin(name: str, at: datetime | None = None) -> None:
        start_session(
            *by("avery"), uuid4(), ids[name], 1,
            StartRequest(
                occurred_at=at or now(), station_id=STATION, loop_id=LOOP,
                loop_version=1, patient_confirmed=True,
            ),
        )  # fmt: skip

    def use(serial: str, name: str, at: datetime | None = None) -> dict[str, Any]:
        line = dict(line_id=uuid4(), lot_id=TUBES, quantity="1")
        request = dict(
            occurred_at=at or now(), serial=serial, serial_version=0,
            capture="barcode", kit={"recipe_id": RECIPE, "components": [line]},
        )  # fmt: skip
        return dict(kind="use", session_id=ids[name], request=request)

    def event(sequence: int, body: dict[str, Any], person: UUID = AVERY) -> Any:
        return dict(sequence=sequence, event_id=uuid4(), recorded_by=person, body=body)

    def send(
        *events: Any, device: UUID = ONE, who: str = "avery", proof: str | None = None
    ) -> list[tuple[str, str | None]]:
        body = SyncRequest.model_validate(
            {"events": events, "proof": proof or SECRETS[device]}
        )
        found: tuple[EventResult, ...] = sync(*by(who), device, body).results
        return [(r.status, r.reason) for r in found]

    def stock(table: str) -> int:
        with admin.connect() as conn:
            found: int = conn.exec_driver_sql(
                f"SELECT count(*) FROM {table} WHERE site_id=%s", (PLACE,)
            ).scalar_one()
        return found

    # A device proves which one it is. One from before that keeps its first proof.
    enrol_device(
        *by("lead"), uuid4(), ONE,
        DeviceRequest(
            occurred_at=now(), key_ref="vault/one",
            proof_hash=sha256(SECRETS[ONE].encode()).hexdigest(),
        ),
    )  # fmt: skip
    # A new device cannot leave its proof out. Only one from before has none.
    bare = DeviceRequest(occurred_at=now(), key_ref="vault/lost")
    refused("proof_required", lambda: enrol_device(*by("lead"), uuid4(), LOST, bare))
    enrol_device(
        *by("lead"), uuid4(), LOST, bare.model_copy(update={"proof_hash": "c" * 64})
    )
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            "UPDATE sync_device SET proof_hash=NULL WHERE device_id=%s", (LOST,)
        )
    # The answer to an enrolment from before was lost. The page asks again, with a proof.
    key, early = uuid4(), uuid4()
    service._change(*by("lead"), key, early, "device.enrolled", bare)
    again = bare.model_copy(update={"proof_hash": "d" * 64})
    assert not enrol_device(*by("lead"), key, early, again).created
    for changed in (
        partial(enrol_device, *by("lead"), key, uuid4(), again),
        partial(enrol_device, *by("lead"), key, early,
                again.model_copy(update={"key_ref": "vault/other"})),
    ):  # fmt: skip
        refused("command_conflict", changed)
    for name in ("L1", "L2", "L5"):
        begin(name)
    assert send(event(1, use("later-1", "L1")), device=LOST) == [("accepted", None)]
    revoke_device(
        *by("lead"), uuid4(), LOST, RevokeRequest(occurred_at=now(), reason="lost")
    )
    moved = stock("stock_movement")
    stolen = event(77, use("later-2", "L2"))
    # The lost tablet knows the name of the other one, but not its secret.
    for wrong in (SECRETS[LOST], "3" * 64):
        refused("device_not_proven", partial(send, stolen, proof=wrong))
    # It was unknown when it was asked for its proof, and enrolled a moment later.
    with patch.object(service, "_PROVEN", text("SELECT CAST(NULL AS boolean)")):
        refused("unknown_device", partial(send, stolen))
    empty = SyncRequest.model_validate({"events": [stolen]})
    refused("device_not_proven", lambda: sync(*by("avery"), ONE, empty))
    # Nor can it have the names and bookings that the other one keeps.
    for claim in (SECRETS[LOST], "3" * 64, None):
        refused("device_not_proven", lambda c=claim: read_copy(*by("avery"), ONE, c))  # type: ignore[misc]
    assert read_copy(*by("avery"), ONE, SECRETS[ONE]).sessions

    # A tablet from before has no proof yet. Without one it gets nothing, and the
    # first look brings one, also when the tablet has nothing to send.
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            "UPDATE sync_device SET proof_hash=NULL WHERE device_id=%s", (ONE,)
        )
    refused("device_not_proven", lambda: read_copy(*by("avery"), ONE))
    # Nor can anybody send in its name.
    refused("device_not_proven", lambda: sync(*by("avery"), ONE, empty))
    # It is revoked while it asks. Then it gets no names, whatever it shows.
    with ThreadPoolExecutor(1) as pool:
        with admin.connect() as conn, conn.begin():
            conn.exec_driver_sql(
                "UPDATE sync_device SET revoked_at=now(), revoked_event_id=enrolled_event_id"
                " WHERE device_id=%s",
                (ONE,),
            )
            asking = pool.submit(read_copy, *by("avery"), ONE, "3" * 64)
            meets_wait(admin)
        refused("device_revoked", lambda: asking.result(20))
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            "UPDATE sync_device SET revoked_at=NULL, revoked_event_id=NULL,"
            " proof_hash=NULL WHERE device_id=%s",
            (ONE,),
        )
    # A secret that can be guessed is not kept, so the real one can still be first.
    for guess in ("x", "3" * 31, "3" * 129):
        refused(
            "device_not_proven",
            lambda guess=guess: read_copy(*by("avery"), ONE, guess),  # type: ignore[misc]
        )
    read_copy(*by("avery"), ONE, SECRETS[ONE])
    refused("device_not_proven", lambda: read_copy(*by("avery"), ONE, "3" * 64))
    assert stock("stock_movement") == moved and stock("sync_result") == 1
    assert send(event(2, use("later-2", "L2")), device=LOST) == [
        ("quarantined", "device_revoked")
    ]
    with denied("23514"), admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE sync_device SET proof_hash=%s WHERE device_id=%s", ("0" * 64, ONE)
        )

    # The server stops between saving an event and carrying it out. The tablet is revoked
    # before it asks again, so the use stays undone.
    third = UUID(int=190_922)
    SECRETS[third] = "5" * 64
    enrol_device(
        *by("lead"), uuid4(), third,
        DeviceRequest(
            occurred_at=now(), key_ref="vault/third",
            proof_hash=sha256(SECRETS[third].encode()).hexdigest(),
        ),
    )  # fmt: skip
    cut = event(1, use("later-4", "L5"))
    with patch.object(service, "_run", side_effect=ConnectionError):
        try:
            send(cut, device=third)
        except ConnectionError:
            pass
    revoke_device(
        *by("lead"), uuid4(), third, RevokeRequest(occurred_at=now(), reason="lost")
    )
    before = stock("stock_movement")
    assert send(cut, device=third) == [("quarantined", "device_revoked")]
    assert stock("stock_movement") == before

    # A report from the future is no evidence, also for a session that never was.
    body = UndeliveredRequest(occurred_at=now(), outcome="missed", reason="ill")
    record_undelivered(
        *by("avery"), uuid4(), views["L3"].booking_id, 1, body, UnscannedStock()
    )
    ahead = now() + timedelta(minutes=4, seconds=50)
    with patch.object(service, "_doubt", return_value=None):
        far = use("later-3", "L3", ahead + timedelta(days=1))
        assert send(event(1, far)) == [("quarantined", "time_in_future")]
    assert read_serial(*by("avery"), "LATER-3").state == "AVAILABLE"
    assert send(event(2, use("later-3", "L3"))) == [
        ("contested", "session_not_delivered")
    ]

    # Each report in a dispute names its own dialyzer.
    assert send(event(3, use("later-4", "L2"))) == [("accepted", None)]
    assert send(event(4, use("later-5", "L2"))) == [
        ("contested", "use_already_recorded")
    ]
    (found,) = [
        d for d in read_disputes(*by("avery")).disputes if d.serial == "LATER-5"
    ]
    named = {(c.serial, c.decision, c.expected_version) for c in found.claims}
    assert named == {("LATER-4", "accepted", 0), ("LATER-5", "contested", 0)}

    # The server stopped after the hold was saved. A colleague's retry finds it.
    hold = event(
        5,
        dict(
            kind="hold", loop_id=LOOP,
            request=dict(
                device_id=ONE, policy_version="1", observed_at=now(), kind="tds",
                value="80", unit="ppm", limit="50",
            ),
        ),
    )  # fmt: skip

    class Stopped(Exception):
        pass

    with patch.object(service, "_settle", side_effect=Stopped):
        try:
            send(hold)
        except Stopped:
            pass
        else:
            raise AssertionError("Expected a stop")
    assert send(hold, who="blair") == [("accepted", None)]
    assert read_quarantine(*by("lead")).total == 3

    # Something else was saved under the number of this event. It stays what it is,
    # and nobody is told that the dangerous value arrived.
    for sequence, value, outcome in (
        (8, "95", ("quarantined", "command_conflict")),
        (9, "9", ("accepted", None)),
    ):
        number = uuid4()
        normal = ReadingRequest(
            meter_id=METER, value="9", unit="ppm", captured_at=now()
        )
        record_reading(*by("avery"), number, normal)
        given = {**normal.model_dump(mode="json"), "value": value}
        sent = event(sequence, dict(kind="reading", request=given))
        assert send({**sent, "event_id": number}) == [outcome]

    # Two tries of one event at the same time. The first refuses it, because the
    # session is a draft. Then the session starts, and the second one could go on.
    late = event(6, use("later-6", "L4"))
    settle = service._settle
    moved = stock("stock_movement")

    def refuse_first(*args: Any) -> Any:
        """Between the two, the other try gets as far as it can."""
        with patch.object(service, "_settle", settle):
            row = settle(*args)
            with admin.begin() as conn:
                conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
                conn.exec_driver_sql(
                    """UPDATE care_session SET state='started', version=2,
                       station_id=%s, loop_version=1 WHERE id=%s""",
                    (STATION, ids["L4"]),
                )
            second = SyncRequest.model_validate({"events": [late]}).events[0]
            outcome = service._run(*by("avery"), ONE, second)
            assert outcome == ("quarantined", "already_settled"), outcome
        return row

    with patch.object(service, "_settle", refuse_first):
        assert send(late) == [("quarantined", "session_not_started")]
    assert stock("stock_movement") == moved
    assert read_serial(*by("avery"), "LATER-6").state == "AVAILABLE"

    # The other way round: the effect is being saved while the refusal is noted.
    good = event(7, use("later-6", "L5"))
    parsed = SyncRequest.model_validate({"events": [good]}).events[0]
    with patch.object(service, "_run", side_effect=Stopped):
        try:
            send(good)
        except Stopped:
            pass
    with ThreadPoolExecutor(2) as pool:
        with admin.connect() as conn, conn.begin():
            # The second try has its place in the line and then waits for the unit.
            conn.exec_driver_sql(
                "SELECT FROM serial_unit WHERE serial='LATER-6' FOR UPDATE"
            )
            running = pool.submit(service._run, *by("avery"), ONE, parsed)
            meets_wait(admin)
            noting = pool.submit(
                settle, by("avery")[0], people["avery"], ONE, parsed,
                ("quarantined", "session_not_started"),
            )  # fmt: skip
            sleep(0.5)
            assert not noting.done()
        assert running.result(20) == ("accepted", None)
        assert noting.result(20).status == "accepted"
    assert send(good) == [("accepted", None)]

    # A lease that ended lets nobody finish, even if nobody else took the job.
    lease = take_job(*by("lead"), "later:job", 1)
    assert lease is not None
    sleep(1.2)
    done: list[int] = []
    try:
        finish_job(*by("lead"), lease, lambda conn: done.append(1))
    except LostLease:
        pass
    else:
        raise AssertionError("Expected a lost lease")
    assert not done and take_job(*by("lead"), "later:job", 30) is not None

    # Nor if the lease ends during the work.
    lease = take_job(*by("lead"), "later:slow", 1)
    assert lease is not None
    try:
        finish_job(*by("lead"), lease, lambda conn: sleep(1.2))
    except LostLease:
        pass
    else:
        raise AssertionError("Expected a lost lease")
    assert take_job(*by("lead"), "later:slow", 30) is not None
    print("Verified access, offline devices and disputes after their review.")
