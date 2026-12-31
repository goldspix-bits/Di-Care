"""Replay what devices recorded offline, with crashes, revocation and leased jobs."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from threading import Event
from time import sleep
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine
from sqlalchemy.exc import DBAPIError

from app.centre.readings.contracts import ReadingRequest
from app.centre.readings.service import record_reading
from app.identity.access import Access, Binding, FixedRoles
from app.jobs.service import LostLease, finish_job, take_job
from app.patients.keys import PatientKeys
from app.sessions.contracts import StartRequest
from app.sessions.lifecycle import Refused
from app.sessions.service import commit_roster, read_roster, start_session
from app.stock.catalogue.service import Catalogue
from app.stock.conflicts.service import read_disputes
from app.stock.issue.contracts import UseRequest
from app.stock.issue.service import read_serial, record_use
from app.sync.contracts import (
    DeviceRequest,
    EventResult,
    RevokeRequest,
    SyncRequest,
)
from app.sync.service import (
    enrol_device,
    list_devices,
    read_copy,
    read_quarantine,
    revoke_device,
    sync,
)
from tools.ci.services.identity import COVER, PRIMARY, SITE

DAY = date(2026, 10, 5)
HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
LOOP, STATION, RECIPE, METER = (UUID(int=100_000 + n) for n in range(1, 5))
DIALYZER, TUBING = (UUID(int=100_010 + n) for n in (0, 1))
LOTS = {DIALYZER: UUID(int=100_020), TUBING: UUID(int=100_021)}
ONE, TWO, LOST = (UUID(int=100_030 + n) for n in range(3))
SECRET = "a" * 64
TABLES = (
    "serial_use", "stock_movement", "serial_claim", "dispute", "asset_reading",
    "loop_hold", "observation", "command_receipt", "sync_result",
)  # fmt: skip


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def seed(admin: Engine, runtime: Engine) -> None:
    owner = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("""
            GRANT SELECT, INSERT, UPDATE (revoked_at, revoked_event_id)
                ON public.sync_device TO scope_reader;
            GRANT SELECT, INSERT, UPDATE (status, reason, settled_at)
                ON public.sync_result TO scope_reader;
            GRANT SELECT, INSERT, UPDATE (fence, lease_until, attempt, finished_at)
                ON public.job_lease TO scope_reader;
            GRANT EXECUTE ON FUNCTION public.covered_at(timestamptz) TO scope_reader;
            GRANT SELECT, INSERT ON public.loop_hold TO scope_reader;
            GRANT EXECUTE ON FUNCTION public.name_hold_reader(uuid, uuid) TO scope_reader
        """)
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
        if not run(
            """SELECT EXISTS (SELECT FROM assignment WHERE relation = 'warehouse'
               AND principal_id = %s AND expires_at > now())""",
            (PRIMARY.principal_id,),
        ).scalar_one():
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,'warehouse','v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (owner[0], UUID(int=100_990), PRIMARY.principal_id, *owner[1:]),
            )
    catalogue = Catalogue(runtime)
    for n, (item, lot) in enumerate(LOTS.items()):
        base = 100_100 + n * 10
        catalogue.add_item(PRIMARY, item, f"SYNC-{n}", "each")
        catalogue.add_conversion(PRIMARY, UUID(int=base), item, 1, "each", "1")
        catalogue.receive(
            PRIMARY, UUID(int=base + 1), "supplier", f"SYNC-GRN-{n}",
            UUID(int=base + 2), item, UUID(int=base), "50", lot, f"SYNC-{n}",
            date(2099, 1, 1), UUID(int=base + 3),
        )  # fmt: skip
    catalogue.add_recipe(
        PRIMARY, RECIPE, "SYNC-KIT", 1, [(UUID(int=100_200), TUBING, "1")]
    )
    for n in range(1, 6):
        catalogue.issue_label(
            PRIMARY, UUID(int=100_300 + n), f"sync-{n}", "OPERATOR", 3,
            "WAREHOUSE", LOTS[DIALYZER], UUID(int=100_103),
        )  # fmt: skip


def verify(admin: Engine, runtime: Engine) -> None:
    seed(admin, runtime)
    avery, blair = (
        Binding(subject=str(s.principal_id), role="capture", scope=s)
        for s in (PRIMARY, COVER)
    )
    manager = Binding(subject=str(PRIMARY.principal_id), role="manager", scope=PRIMARY)
    access = Access(
        runtime,
        "demo",
        (avery, blair, manager),
        FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )
    who, boss = (access, avery.subject, avery), (access, manager.subject, manager)

    def now() -> datetime:
        return datetime.now(UTC)

    def counts() -> dict[str, int]:
        with admin.connect() as conn:
            return {
                t: conn.exec_driver_sql(f"SELECT count(*) FROM {t}").scalar_one()
                for t in TABLES
            }

    def grew(before: dict[str, int], **expected: int) -> None:
        after = counts()
        actual = {t: after[t] - before[t] for t in TABLES if after[t] != before[t]}
        assert actual == expected, actual

    def use(serial: str, session: UUID, **changes: Any) -> dict[str, Any]:
        line = dict(line_id=uuid4(), lot_id=LOTS[TUBING], quantity="1")
        request = {
            "occurred_at": now(),
            "serial": serial,
            "serial_version": 0,
            "capture": "barcode",
            "kit": {"recipe_id": RECIPE, "components": [line]},
            **changes,
        }
        return dict(kind="use", session_id=session, request=request)

    def reading(value: str = "9", at: datetime | None = None) -> dict[str, Any]:
        request = dict(meter_id=METER, value=value, unit="ppm", captured_at=at or now())
        return dict(kind="reading", request=request)

    def event(
        sequence: int, body: dict[str, Any], by: Binding = avery, id: UUID | None = None
    ) -> dict[str, Any]:
        return dict(
            sequence=sequence,
            event_id=id or uuid4(),
            recorded_by=by.scope.principal_id,
            body=body,
        )

    def send(
        device: UUID, *events: dict[str, Any], by: Binding = avery
    ) -> tuple[EventResult, ...]:
        request = SyncRequest.model_validate({"proof": "s" * 64, "events": events})
        return sync(access, by.subject, by, device, request).results

    def said(results: tuple[EventResult, ...]) -> list[tuple[int, str, str | None]]:
        return [(r.sequence, r.status, r.reason) for r in results]

    def answered(
        expected: list[tuple[int, str, str | None]], results: tuple[EventResult, ...]
    ) -> None:
        assert said(results) == expected, said(results)

    content = (
        HEADER + "".join(f"Y{n},{SITE},{DAY},AM,Y,HD,PAYER\n" for n in range(1, 5))
    ).encode()
    commit_roster(*who, uuid4(), content, sha256(content).hexdigest(), DAY, now())
    sessions = {}
    for view in read_roster(*who, DAY).sessions:
        sessions[view.source_booking_id] = view.session_id
        start_session(
            *who, uuid4(), view.session_id, 1,
            StartRequest(
                occurred_at=now(), station_id=STATION, loop_id=LOOP, loop_version=1,
                patient_confirmed=True,
            ),
        )  # fmt: skip

    # Only a manager enrols devices. The raw key never reaches the server.
    enrol = DeviceRequest(
        occurred_at=now(), key_ref="safe/device-one", proof_hash="b" * 64
    )
    try:
        enrol_device(*who, uuid4(), ONE, enrol)
    except PermissionError:
        pass
    else:
        raise AssertionError("Expected denial")
    for device in (ONE, TWO, LOST):
        enrol_device(*boss, uuid4(), device, enrol)

    # Two devices were offline with the same version of one dialyzer. The one that
    # recorded last reconnects first. Both observations stay, and stock moves once.
    first = event(1, use("sync-1", sessions["Y1"]))
    second = event(1, use("sync-1", sessions["Y2"]))
    before = counts()
    answered([(1, "accepted", None)], send(TWO, second))
    answered([(1, "contested", "serial_in_use")], send(ONE, first))
    grew(before, serial_use=1, stock_movement=2, serial_claim=2, dispute=1,
         observation=2, command_receipt=2, sync_result=2)  # fmt: skip
    assert read_serial(*who, "SYNC-1").state == "HELD"
    assert len(read_disputes(*who).disputes) >= 1

    # The answer was lost. The whole batch again, in any split, changes nothing.
    before = counts()
    answered([(1, "contested", "serial_in_use")], send(ONE, first))
    answered([(1, "accepted", None)], send(TWO, second))
    grew(before)
    # One sequence has one event. What came first stays.
    for other in (event(1, reading()), {**first, "body": reading()}):
        answered([(1, "conflict", "sequence_conflict")], send(ONE, other))
    # Nor can an event come back under another sequence or device.
    moved = {**first, "sequence": 9}
    answered([(9, "conflict", "event_conflict")], send(ONE, moved))
    answered([(9, "conflict", "event_conflict")], send(TWO, moved))
    grew(before)

    def direct(statement: str) -> None:
        try:
            with admin.begin() as conn:
                conn.exec_driver_sql(statement)
        except DBAPIError as error:
            assert getattr(error.orig, "sqlstate", None) in ("23514", "55000"), error
            return
        raise AssertionError("Expected denial: " + statement)

    # The server stops after each step. A repeat finishes the work exactly once.
    for sequence, step in ((2, "_run"), (3, "_settle")):
        waiting = event(sequence, reading())
        before = counts()
        with patch(f"app.sync.service.{step}", side_effect=KeyboardInterrupt):
            try:
                send(ONE, waiting)
            except KeyboardInterrupt:
                pass
            else:
                raise AssertionError("Expected a stop")
        # What waits here can be settled, but its content cannot change with it.
        assert read_quarantine(*boss).waiting == 1
        direct(
            "UPDATE sync_result SET status='accepted', settled_at=now(), body='{}'"
            " WHERE status='received'"
        )
        answered([(sequence, "accepted", None)], send(ONE, waiting))
        grew(before, asset_reading=1, observation=1, command_receipt=1, sync_result=1)
    # So do two connections that send it together.
    twin = event(4, reading())
    before = counts()
    with ThreadPoolExecutor(2) as pool:
        both = list(pool.map(lambda _: said(send(ONE, twin)), range(2)))
    assert both == [[(4, "accepted", None)]] * 2, both
    grew(before, asset_reading=1, observation=1, command_receipt=1, sync_result=1)

    # One bad event does not stop the others, and none is lost.
    before = counts()
    early = now() - timedelta(days=30)
    batch = (
        event(5, use("sync-none", sessions["Y3"])),
        event(6, reading(at=early)),
        event(7, reading(at=now() + timedelta(hours=2))),
        event(8, reading(), by=blair),
        event(10, reading()),
    )
    assert said(send(ONE, *batch)) == [
        (5, "quarantined", "unknown_serial"),
        (6, "quarantined", "no_cover"),
        (7, "quarantined", "clock_ahead"),
        (8, "quarantined", "other_person"),
        (10, "accepted", None),
    ]
    grew(before, asset_reading=1, observation=1, command_receipt=1, sync_result=5)
    kept = read_quarantine(*boss)
    assert [(q.device_id, q.sequence, q.reason) for q in kept.events] == [
        (ONE, 5, "unknown_serial"),
        (ONE, 6, "no_cover"),
        (ONE, 7, "clock_ahead"),
        (ONE, 8, "other_person"),
    ]
    assert kept.events[1].event_id == batch[1]["event_id"]
    assert kept.waiting == 0 and kept.oldest_received_at is not None

    # Cover means the same role at that time. Another role is not enough.
    for n, (relation, start, end, answer) in enumerate(
        (
            ("billing", 90, 70, ("quarantined", "no_cover")),
            ("capture", 60, 40, ("accepted", None)),
        )
    ):
        with admin.begin() as conn:
            conn.exec_driver_sql(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-%s*interval '1 day',now()-%s*interval '1 day')""",
                (
                    PRIMARY.operator_id, UUID(int=100_980 + n), PRIMARY.principal_id,
                    PRIMARY.site_id, PRIMARY.entity_id, relation, start, end,
                ),
            )  # fmt: skip
        at = now() - timedelta(days=(start + end) // 2)
        answered([(20 + n, *answer)], send(ONE, event(20 + n, reading(at=at))))

    # A hold that the device latched arrives like any other event.
    hold: dict[str, Any] = dict(
        kind="hold",
        loop_id=LOOP,
        request=dict(
            device_id=ONE, observed_at=now(), policy_version="1", kind="tds",
            value="80", unit="ppm", limit="50",
        ),
    )  # fmt: skip
    before = counts()
    first = event(11, hold)
    answered([(11, "accepted", None)], send(ONE, first))
    grew(before, loop_hold=1, observation=1, command_receipt=1, sync_result=1)
    # Another reader makes no other hold, and a release has to know every name.
    before = counts()
    named = {**hold["request"], "also_recorded_by": COVER.principal_id}
    again = {**first, "body": {**hold, "request": named}}
    for _ in range(2):
        answered([(11, "accepted", None)], send(ONE, again))
    grew(before)
    # Any other change is another event.
    other = {**first, "body": {**hold, "request": {**named, "value": "90"}}}
    answered([(11, "conflict", "sequence_conflict")], send(ONE, other))
    answered(
        [(11, "conflict", "sequence_conflict")],
        send(ONE, {**again, "event_id": uuid4()}),
    )
    # Whoever is signed in by now, a hold counts. It can only stop a loop.
    old = {**hold, "request": {**hold["request"], "observed_at": early}}
    answered([(12, "accepted", None)], send(ONE, event(12, old), by=blair))
    # A device cannot speak for another one.
    refused("other_device", lambda: send(TWO, event(2, hold)))

    # Revoked in the middle of an outage. What it kept is evidence, without effect.
    done = event(1, reading())
    answered([(1, "accepted", None)], send(LOST, done))
    stop = RevokeRequest(occurred_at=now(), reason="lost")
    key = uuid4()
    # Until then it may hold what a scan needs, and nothing that cannot be used.
    copy = read_copy(*who, LOST, SECRET)
    known = {serial.serial for serial in copy.serials}
    assert "SYNC-2" in known and "SYNC-1" not in known, known
    mine = {s.source_booking_id: s for s in copy.sessions if s.service_date == DAY}
    assert {"Y3", "Y4"} <= set(mine) and "Y2" not in mine, set(mine)
    assert (mine["Y3"].session_id, mine["Y3"].patient_ref) == (sessions["Y3"], "Y")
    assert mine["Y3"].started_at is not None and mine["Y3"].started_at < copy.taken_at
    assert LOTS[TUBING] in {lot.lot_id for lot in copy.lots}
    assert RECIPE in {kit.recipe_id for kit in copy.kits} and copy.complete
    assert sessions["Y2"] in {s.session_id for s in copy.scanned}
    assert STATION in copy.stations
    with admin.connect() as conn:
        zone: str = conn.exec_driver_sql(
            "SELECT timezone FROM site WHERE operator_id=%s AND id=%s",
            (PRIMARY.operator_id, PRIMARY.site_id),
        ).scalar_one()
    assert copy.timezone == zone
    assert METER in {meter.meter_id for meter in copy.meters}
    assert not {b.session_id for b in copy.booked} & {
        s.session_id for s in copy.sessions
    }
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            "UPDATE stock_lot SET expiry='2020-01-01' WHERE id=%s", (LOTS[TUBING],)
        )
    assert LOTS[TUBING] not in {
        lot.lot_id for lot in read_copy(*who, LOST, SECRET).lots
    }
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            "UPDATE stock_lot SET expiry='2099-01-01' WHERE id=%s", (LOTS[TUBING],)
        )
    refused("unknown_device", lambda: read_copy(*who, uuid4(), SECRET))
    for denied in (lambda: read_copy(*boss, LOST, SECRET), lambda: list_devices(*who)):
        try:
            denied()
        except PermissionError:
            pass
        else:
            raise AssertionError("Expected denial")
    # Its online request is still being saved when the device is revoked.
    delayed, saving, go = event(6, reading()), Event(), Event()

    def held_up(_: Connection) -> None:
        saving.set()
        assert go.wait(20)

    pool = ThreadPoolExecutor(2)
    given_late = ReadingRequest(**delayed["body"]["request"])
    first_try = pool.submit(
        record_reading, *who, delayed["event_id"], given_late, held_up
    )
    assert saving.wait(20)
    revoke_device(*boss, key, LOST, stop)
    revoke_device(*boss, key, LOST, stop)
    copied = pool.submit(send, LOST, delayed)
    sleep(0.5)
    go.set()
    first_try.result(20)
    answered([(6, "accepted", None)], copied.result(20))
    pool.shutdown()
    refused("already_revoked", lambda: revoke_device(*boss, uuid4(), LOST, stop))
    refused("device_revoked", lambda: read_copy(*who, LOST, SECRET))
    listed = {d.device_id: d for d in list_devices(*boss).devices}
    assert listed[LOST].revoked_at and not listed[ONE].revoked_at
    assert listed[LOST].enrolled_by == PRIMARY.principal_id
    assert listed[LOST].last_received_at and listed[LOST].quarantined == 0
    order = [d.revoked_at is not None for d in list_devices(*boss).devices]
    assert order == sorted(order)
    before = counts()
    offline = event(2, use("sync-2", sessions["Y3"]))
    for _ in range(2):
        answered([(2, "quarantined", "device_revoked")], send(LOST, offline))
    grew(before, sync_result=1)
    listed = {d.device_id: d for d in list_devices(*boss).devices}
    assert listed[LOST].quarantined == 1
    answered([(1, "accepted", None)], send(LOST, done))
    # Its first request arrived before the device was revoked, and the answer was lost.
    arrived = event(3, reading())
    record_reading(
        *who, arrived["event_id"], ReadingRequest(**arrived["body"]["request"])
    )
    before = counts()
    for _ in range(2):
        answered([(3, "accepted", None)], send(LOST, arrived))
    grew(before, sync_result=1)
    assert 3 not in {
        q.sequence for q in read_quarantine(*boss).events if q.device_id == LOST
    }
    # So did a use that was recorded online.
    online = event(5, use("sync-3", sessions["Y4"]))
    given = UseRequest(**online["body"]["request"])
    record_use(*who, online["event_id"], sessions["Y4"], 2, given)
    before = counts()
    for _ in range(2):
        answered([(5, "accepted", None)], send(LOST, online))
    grew(before, sync_result=1)
    # Another value under that number is not this reading.
    changed = event(4, reading())
    record_reading(
        *who, changed["event_id"], ReadingRequest(**changed["body"]["request"])
    )
    other_value = {**changed["body"]["request"], "value": "77"}
    changed = {**changed, "body": {"kind": "reading", "request": other_value}}
    answered([(4, "quarantined", "device_revoked")], send(LOST, changed))
    # The online request can even arrive after its copy was refused. Then it counts, and
    # nobody is asked to look at the copy.
    behind = event(7, reading())
    answered([(7, "quarantined", "device_revoked")], send(LOST, behind))
    before_it = read_quarantine(*boss)
    assert 7 in {q.sequence for q in before_it.events if q.device_id == LOST}
    kept_here = {d.device_id: d.quarantined for d in list_devices(*boss).devices}
    record_reading(
        *who, behind["event_id"], ReadingRequest(**behind["body"]["request"])
    )
    after_it = read_quarantine(*boss)
    assert 7 not in {q.sequence for q in after_it.events if q.device_id == LOST}
    # What has another value under its number stays there.
    assert 4 in {q.sequence for q in after_it.events if q.device_id == LOST}
    assert after_it.total == before_it.total - 1
    now_here = {d.device_id: d.quarantined for d in list_devices(*boss).devices}
    assert now_here[LOST] == kept_here[LOST] - 1
    answered([(7, "accepted", None)], send(LOST, behind))
    # The very same reading of somebody else under that number is not this one.
    theirs = event(8, reading())
    record_reading(
        access, blair.subject, blair, theirs["event_id"],
        ReadingRequest(**theirs["body"]["request"]),
    )  # fmt: skip
    for _ in range(2):
        answered([(8, "quarantined", "device_revoked")], send(LOST, theirs))
    assert read_quarantine(*boss).total == after_it.total + 1
    # The same holds for a use.
    record_use(
        *who, offline["event_id"], sessions["Y3"], 2,
        UseRequest(**offline["body"]["request"]),
    )  # fmt: skip
    assert read_quarantine(*boss).total == after_it.total
    answered([(2, "accepted", None)], send(LOST, offline))
    assert read_serial(*who, "SYNC-2").uses == 1
    refused("unknown_device", lambda: send(uuid4(), event(1, reading())))

    # Not even the owner of the tables can rewrite evidence or bring a device back.
    for statement in (
        "UPDATE sync_result SET body='{}'",
        "UPDATE sync_result SET status='accepted', reason=NULL WHERE status='quarantined'",
        "DELETE FROM sync_result",
        "UPDATE sync_device SET revoked_at=NULL, revoked_event_id=NULL"
        " WHERE revoked_at IS NOT NULL",
        "DELETE FROM sync_device",
    ):
        direct(statement)

    # One worker at a time. The effect and the end of the job commit together.
    effects: list[int] = []

    def work(conn: Connection) -> None:
        effects.append(1)

    slow = take_job(*who, "nightly-totals", 60)
    assert slow is not None and (slow.fence, slow.attempt) == (1, 1)
    assert take_job(*who, "nightly-totals", 60) is None
    with admin.begin() as conn:
        conn.exec_driver_sql("UPDATE job_lease SET lease_until=now()-interval '1 s'")
    next_one = take_job(*who, "nightly-totals", 60)
    assert next_one is not None and (next_one.fence, next_one.attempt) == (2, 2)
    # The first worker wakes up late. Its old lease is worth nothing.
    try:
        finish_job(*who, slow, work)
    except LostLease:
        assert effects == []
    else:
        raise AssertionError("A stale worker wrote")
    finish_job(*who, next_one, work)
    # It was killed after its commit. Nobody does the job again, even much later.
    brief = take_job(*who, "brief", 1)
    assert brief is not None
    finish_job(*who, brief, lambda conn: None)
    sleep(1.2)
    assert take_job(*who, "brief", 60) is None
    assert take_job(*who, "nightly-totals", 60) is None and effects == [1]
    with ThreadPoolExecutor(4) as pool:
        taken = list(pool.map(lambda _: take_job(*who, "one-winner", 60), range(4)))
    assert sum(lease is not None for lease in taken) == 1
    print("Verified device replay, quarantine, revocation and leased jobs.")
