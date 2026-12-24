"""Prove readings, reviews and an authorised release on PostgreSQL."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from time import sleep
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from app.centre.guard.service import stations
from app.centre.outages.contracts import FaultRequest, ReturnRequest
from app.centre.outages.service import faulty, open_fault, read_faults, return_asset
from app.centre.readings.contracts import ReadingRequest, ReleaseRequest
from app.centre.readings.service import read_loop, record_reading, release_loop
from app.centre.writer.contracts import ContactRequest, HoldRequest
from app.centre.writer.service import blocks, record_hold, renew_contact
from app.identity.access import Access, Binding, FixedRoles
from app.identity.proof import Evidence, issue_proof
from app.identity.scope import Scope, scoped_transaction
from app.sessions.contracts import StartRequest
from app.sessions.lifecycle import Refused
from app.sessions.service import commit_roster, read_roster, start_session
from tools.ci.services.identity import (
    AVERY,
    BLAIR,
    COVER,
    PRIMARY,
    SECOND,
    SITE,
    SITE_ONLY,
    A,
    X,
    denied,
)

LOOP, OTHER_LOOP, STATION, OTHER_STATION, POLICY = (
    UUID(int=i) for i in range(16_001, 16_006)
)
TDS, CHLORINE, HOURS, OTHER_TDS = (UUID(int=i) for i in range(16_010, 16_014))
LEAD, LEAD_AVERY, LEAD_COVER = (UUID(int=i) for i in range(16_020, 16_023))
WRITER = UUID(int=16_030)
DAY = date(2026, 6, 1)
NOW = datetime.now(UTC)
OUTSIDER = UUID(int=16_900)
HEADER = b"source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
OWNER = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)
AT = " WHERE operator_id=%s AND site_id=%s AND entity_id=%s AND loop_id=%s"
WAITING = """SELECT count(*) FROM pg_stat_activity
    WHERE datname = current_database() AND wait_event_type = 'Lock'"""


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def seed(admin: Engine) -> None:
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("""
            GRANT SELECT, INSERT ON public.import_batch, public.import_row,
                public.external_booking, public.care_session, public.session_event,
                public.service_disposition, public.observation, public.command_receipt,
                public.loop_hold, public.asset_reading TO scope_reader;
            GRANT INSERT ON public.event_audit, public.event_outbox TO scope_reader;
            GRANT UPDATE (state, version, station_id, loop_version)
                ON public.care_session TO scope_reader;
            GRANT SELECT, UPDATE (operator_id)
                ON public.centre_loop, public.centre_station TO scope_reader;
            GRANT SELECT, UPDATE (sequence, pending) ON public.writer_contact TO scope_reader;
            GRANT SELECT, INSERT, UPDATE (consumed_event)
                ON public.step_up_proof TO scope_reader;
            GRANT SELECT ON public.asset_meter, public.loop_policy, public.loop_check,
                public.release_evidence, public.release_check TO scope_reader;
            GRANT SELECT, INSERT, UPDATE (return_event_id)
                ON public.asset_fault TO scope_reader;
            GRANT EXECUTE ON FUNCTION public.works_here(uuid) TO scope_reader;
            GRANT EXECUTE ON FUNCTION public.release_loop(uuid, uuid, bigint, integer,
                uuid[], uuid, text) TO scope_reader;
        """)
        for scope in (PRIMARY, SECOND, SITE_ONLY):
            owner = (scope.operator_id, scope.site_id, scope.entity_id)
            for loop, station in ((LOOP, STATION), (OTHER_LOOP, OTHER_STATION)):
                run(
                    """INSERT INTO centre_loop
                        (operator_id,site_id,entity_id,loop_id,version,status,policy_id,
                         released_at,release_until,confirmed_version,confirmed_at,confirmed_until)
                        VALUES (%s,%s,%s,%s,1,'released',%s,now(),now()+interval '1 hour',
                                1,now(),now()+interval '1 hour')""",
                    (*owner, loop, POLICY),
                )
                run(
                    """INSERT INTO centre_station
                        (operator_id,site_id,entity_id,station_id,loop_id)
                        VALUES (%s,%s,%s,%s,%s)""",
                    (*owner, station, loop),
                )
        for meter, loop, kind, unit, cumulative in (
            (TDS, LOOP, "tds", "ppm", False),
            (CHLORINE, LOOP, "chlorine", "ppm", False),
            (HOURS, LOOP, "machine_hours", "h", True),
            (OTHER_TDS, OTHER_LOOP, "tds", "ppm", False),
        ):
            run(
                """INSERT INTO asset_meter (operator_id,site_id,entity_id,id,asset_id,
                       asset_kind,loop_id,kind,unit,revision,cumulative)
                   VALUES (%s,%s,%s,%s,%s,'loop',%s,%s,%s,1,%s)""",
                (*OWNER, meter, loop, loop, kind, unit, cumulative),
            )
        for grant, person, parent in (
            (LEAD, BLAIR, None),
            (LEAD_AVERY, AVERY, None),
            (LEAD_COVER, BLAIR, LEAD_AVERY),
        ):
            run(
                """INSERT INTO assignment (operator_id,id,principal_id,site_id,entity_id,
                       relation,model_version,starts_at,expires_at,delegated_from)
                   VALUES (%s,%s,%s,%s,%s,'release','v1',now()-interval '1 hour',
                           now()+interval '1 day',%s)""",
                (A, grant, person, SITE, X, parent),
            )
        run(
            """INSERT INTO cover_grant (operator_id,assignment_id,delegate_id,starts_at,ends_at)
               VALUES (%s,%s,%s,now()-interval '1 hour',now()+interval '1 day')""",
            (A, LEAD_COVER, BLAIR),
        )


def policy(admin: Engine, revision: int, *checks: tuple[str, str, int]) -> None:
    with admin.begin() as conn:
        conn.exec_driver_sql(
            """INSERT INTO loop_policy (operator_id,site_id,entity_id,id,loop_id,revision,
                   release_minutes) VALUES (%s,%s,%s,%s,%s,%s,60)""",
            (*OWNER, uuid4(), LOOP, revision),
        )
        for kind, maximum, age in checks:
            conn.exec_driver_sql(
                """INSERT INTO loop_check (operator_id,site_id,entity_id,loop_id,revision,
                       kind,unit,maximum,max_age_minutes)
                   VALUES (%s,%s,%s,%s,%s,%s,'ppm',%s,%s)""",
                (*OWNER, LOOP, revision, kind, maximum, age),
            )


def verify(admin: Engine, runtime: Engine) -> None:
    seed(admin)

    def bound(scope: Scope, role: str) -> Binding:
        return Binding(subject=str(scope.principal_id), role=role, scope=scope)

    nurse, lead = bound(PRIMARY, "capture"), replace(PRIMARY, principal_id=BLAIR)
    releaser = bound(replace(lead, assignment_id=LEAD), "release")
    own = bound(replace(PRIMARY, assignment_id=LEAD_AVERY), "release")
    cover = bound(replace(lead, assignment_id=LEAD_COVER), "release")
    # Blair also covers for Avery at the chairside.
    helper = bound(COVER, "capture")
    # The configuration says release, but the assignment does not.
    pretender = bound(PRIMARY, "release")
    abroad, site_only = bound(SECOND, "capture"), bound(SITE_ONLY, "capture")
    access = Access(
        runtime,
        "demo",
        (nurse, helper, releaser, own, cover, pretender, abroad, site_only),
        FixedRoles(),
    )

    def owner_sql(sql: str, *params: object) -> None:
        with admin.begin() as conn:
            conn.exec_driver_sql(sql, params)

    def read(
        value: str,
        meter: UUID = TDS,
        unit: str = "ppm",
        ago: float = 0,
        key: UUID | None = None,
        by: Binding = nurse,
    ) -> UUID:
        return record_reading(
            access, by.subject, by, key or uuid4(),
            ReadingRequest(
                meter_id=meter, value=value, unit=unit,
                captured_at=datetime.now(UTC) - timedelta(minutes=ago),
            ),
        ).result.reading_id  # fmt: skip

    def review(reading: UUID) -> object:
        with admin.connect() as conn:
            return conn.scalar(
                text("SELECT review FROM asset_reading WHERE id=:id"), {"id": reading}
            )

    def proof(by: Binding, action: str = "loop.release", loop: UUID = LOOP) -> UUID:
        with scoped_transaction(runtime, by.scope) as conn:
            return issue_proof(
                conn, by.scope, action, f"loop/{loop}",
                Evidence("mfa", datetime.now(UTC)),
            ).proof_id  # fmt: skip

    def version() -> int:
        with admin.connect() as conn:
            found: int = conn.exec_driver_sql(
                "SELECT version FROM centre_loop" + AT, (*OWNER, LOOP)
            ).scalar_one()
        return found

    def release(
        *evidence: UUID,
        by: Binding = releaser,
        revision: int = 1,
        expected: int | None = None,
        given: UUID | None = None,
        key: UUID | None = None,
        loop: UUID = LOOP,
        when: datetime = datetime.now(UTC),  # One moment, so that a retry is identical.
    ) -> bool:
        return release_loop(
            access, by.subject, by, key or uuid4(), loop, expected or version(),
            ReleaseRequest(
                released_at=when, policy_revision=revision,
                readings=evidence, proof_id=given or proof(by), reason="lab_check",
            ),
        ).created  # fmt: skip

    content = HEADER + b"".join(
        f"REL-{n},{SITE},{DAY},AM,REL-PT-{n},HD,PAYER\n".encode() for n in range(30)
    )
    commit_roster(
        access, nurse.subject, nurse, uuid4(), content, sha256(content).hexdigest(),
        DAY, datetime(2026, 5, 31, 12, tzinfo=UTC),
    )  # fmt: skip
    drafts = iter(
        read_roster(access, nurse.subject, nurse, DAY, None, None, 100).sessions
    )

    def begin(loop: UUID = LOOP, station: UUID = STATION) -> object:
        draft = next(drafts)
        return start_session(
            access, nurse.subject, nurse, uuid4(), draft.session_id, draft.version,
            StartRequest(
                occurred_at=datetime.now(UTC), station_id=station, loop_id=loop,
                loop_version=version() if loop == LOOP else 1, patient_confirmed=True,
            ),
        )  # fmt: skip

    def shown(loop: UUID = LOOP) -> str:
        found = stations(access, nurse.subject, nurse, blocks)
        (state,) = {s.readiness for s in found if s.loop_id == loop}
        return state

    # Unclear readings are kept as they were sent, and marked for review.
    assert review(read("12", unit="mg/l")) == "wrong_unit"
    assert review(read("100", HOURS, "h", ago=9)) is None
    assert review(read("90", HOURS, "h", ago=8)) == "counter_reset"
    # A late reading is compared with the one before it, not with the newest.
    assert review(read("95", HOURS, "h", ago=10)) is None
    assert review(read("12", ago=-30)) == "future"
    refused("unknown_meter", lambda: read("1", meter=uuid4()))

    # Without a site policy nothing is judged and nothing can be released.
    clean = read("12")
    refused("policy_missing", lambda: release(clean))
    policy(admin, 1, ("tds", "50", 30), ("chlorine", "0.1", 30))

    # A reading over the limit holds the loop in the same transaction.
    same = uuid4()
    # Until every check of the policy has a reading, nobody starts.
    assert shown() == "stale"
    refused("release_stale", begin)
    read("0", CHLORINE)
    assert read("50", ago=0.2) and shown() == "released"
    assert read("50.000001", key=same) == same == read_again(read, same)
    assert shown() == "held" and shown(OTHER_LOOP) == "released"
    refused("release_held", begin)
    begin(OTHER_LOOP, OTHER_STATION)
    tds, chlorine = read("12"), read("0", CHLORINE)
    assert shown() == "held"

    # Every condition of the release, one at a time.
    refused("evidence_incomplete", lambda: release(tds))
    refused("evidence_incomplete", lambda: release(chlorine))
    refused("evidence_incomplete", lambda: release(tds, tds))
    refused("evidence_incomplete", lambda: release(tds, chlorine, clean))
    refused("evidence_incomplete", lambda: release(clean, chlorine))
    refused("evidence_incomplete", lambda: release(tds, uuid4()))
    refused("stale_policy", lambda: release(tds, chlorine, revision=2))
    refused("stale_version", lambda: release(tds, chlorine, expected=9))
    refused("unknown_loop", lambda: release(
        tds, chlorine, loop=POLICY, given=proof(releaser, loop=POLICY)
    ))  # fmt: skip
    refused("step_up_required", lambda: release(tds, chlorine, given=uuid4()))
    refused(
        "step_up_required",
        lambda: release(tds, chlorine, given=proof(releaser, loop=OTHER_LOOP)),
    )
    refused(
        "step_up_required",
        lambda: release(
            tds, chlorine, given=proof(releaser, "stock.adjustment.decide")
        ),
    )
    # The person who read the values cannot release, not even through somebody else.
    refused("not_independent", lambda: release(tds, chlorine, by=own))
    refused("not_independent", lambda: release(tds, chlorine, by=cover))
    for wrong in (pretender, nurse, abroad):
        with denied():
            release(tds, chlorine, by=wrong, given=proof(wrong))
    # A newer reading replaces the evidence, also one that is unclear.
    newer = read("13", unit="mg/l")
    refused("evidence_incomplete", lambda: release(tds, chlorine))
    refused("evidence_incomplete", lambda: release(newer, chlorine))
    tds = read("13")
    # So does a new site policy.
    policy(admin, 2, ("tds", "12", 30), ("chlorine", "0.1", 30))
    refused("stale_policy", lambda: release(tds, chlorine))
    refused("evidence_incomplete", lambda: release(tds, chlorine, revision=2))
    tds = read("11")

    # A designated writer has to be in contact, with nothing waiting.
    owner_sql(
        """INSERT INTO writer_contact (operator_id,site_id,entity_id,loop_id,device_id)
           VALUES (%s,%s,%s,%s,%s)""",
        *OWNER, LOOP, WRITER,
    )  # fmt: skip
    refused("release_unknown", lambda: release(tds, chlorine, revision=2))

    def contact(sequence: int) -> tuple[str, tuple[UUID, ...]]:
        done = renew_contact(
            access, nurse.subject, nurse, LOOP,
            ContactRequest(
                device_id=WRITER, sequence=sequence, pending=0, holds=(same,)
            ),
        )  # fmt: skip
        return done.readiness, done.released

    assert contact(1) == ("held", ())
    # Nothing above changed the loop, closed a hold or spent a usable proof.
    assert version() == 1 and shown() == "held"
    good, key = proof(releaser), uuid4()
    view = read_loop(access, releaser.subject, releaser, LOOP)
    assert (view.loop_version, view.readiness, view.policy_revision) == (1, "held", 2)
    assert [h.hold_id for h in view.holds] == [same]
    assert {c.kind: c.reading_id for c in view.checks} == {
        "tds": tds,
        "chlorine": chlorine,
    }
    evidence = (tds, chlorine)
    assert release(*evidence, revision=2, given=good, key=key) is True
    assert version() == 2 and shown() == "released"
    assert contact(2) == ("released", (same,))
    begin()
    # A repeated request changes nothing. The proof and evidence are used up.
    assert release(*evidence, revision=2, given=good, key=key, expected=1) is False
    refused("step_up_required", lambda: release(*evidence, revision=2, given=good))
    with admin.connect() as conn:
        assert conn.exec_driver_sql(
            """SELECT e.version, e.policy_revision, count(c.kind), h.release_event_id = e.id
               FROM release_evidence e JOIN release_check c
                 ON (c.operator_id, c.release_id) = (e.operator_id, e.id)
               JOIN loop_hold h ON h.id = %s GROUP BY 1, 2, 4""",
            (same,),
        ).one() == (2, 2, 2, True)

    evidence_ends(admin, read, shown, begin)

    # An expired release blocks again, and only another decision renews it.
    owner_sql(
        "UPDATE centre_loop SET version=version+1, release_until=now()" + AT,
        *OWNER,
        LOOP,
    )
    assert shown() == "stale"
    # The clock of this device runs ahead, so its times look newer than the hold.
    early = (read("9", ago=-0.03), read("0", CHLORINE, ago=-0.03))
    # A hold from a device counts like one from a reading, and so does its reporter.
    reported = record_hold(
        access, nurse.subject, nurse, uuid4(), LOOP,
        HoldRequest(
            device_id=WRITER, observed_at=datetime.now(UTC), policy_version="lab-1",
            kind="tds", value="61", unit="ppm", limit="50",
        ),
    ).result.hold_id  # fmt: skip
    # Evidence from before the hold cannot answer it.
    refused("evidence_incomplete", lambda: release(*evidence, revision=5))
    sleep(2.5)
    contact(3)
    refused("evidence_incomplete", lambda: release(*early, revision=5))
    evidence = (read("10"), read("0", CHLORINE))

    # The runtime cannot take any of these steps by itself.
    for sql in (
        "UPDATE centre_loop SET status='released'",
        "UPDATE loop_hold SET release_event_id=id",
        "INSERT INTO release_evidence DEFAULT VALUES",
        "INSERT INTO release_check DEFAULT VALUES",
        "UPDATE loop_check SET maximum=999",
        "UPDATE asset_reading SET value=1",
        "DELETE FROM asset_reading",
    ):
        with denied("42501"), scoped_transaction(runtime, releaser.scope) as conn:
            conn.exec_driver_sql(sql)
    for sql in (
        "UPDATE asset_reading SET review=NULL",
        "UPDATE release_evidence SET version=9",
        "DELETE FROM release_check",
        "UPDATE loop_check SET maximum=999",
    ):
        with denied("55000"), admin.begin() as conn:
            conn.exec_driver_sql(sql)
    # Called directly, the function repeats every check.
    with denied("42501"), scoped_transaction(runtime, nurse.scope) as conn:
        conn.execute(CALL, dict(event=reported, loop=LOOP, proof=good))
    with denied("DC016"), scoped_transaction(runtime, releaser.scope) as conn:
        conn.execute(CALL, dict(event=reported, loop=LOOP, proof=good))
    # A spent proof for one loop does not open another in the same command.
    with denied("DC016"), scoped_transaction(runtime, releaser.scope) as conn:
        conn.execute(CALL, dict(event=key, loop=OTHER_LOOP, proof=good))
    for other in (abroad, site_only):
        with scoped_transaction(runtime, other.scope) as conn:
            for table in ("asset_reading", "release_evidence", "loop_policy"):
                assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0
        refused("unknown_meter", lambda b=other: read("1", by=b))  # type: ignore[misc]

    # Two releases of one version: exactly one wins.
    contact(4)
    with ThreadPoolExecutor(2) as pool:
        now = version()
        both = [
            pool.submit(release, *evidence, revision=5, expected=now) for _ in range(2)
        ]
        results = []
        for one in both:
            try:
                results.append(str(one.result(20)))
            except Refused as error:
                results.append(error.code)
    assert sorted(results) == ["True", "stale_version"], results
    begin()

    # Without a hold, a release still needs recent readings from somebody else.
    contact(5)
    old = (read("9", ago=40), read("0", CHLORINE, ago=40))
    refused("evidence_incomplete", lambda: release(*old, revision=5))
    evidence = (read("9"), read("0", CHLORINE))
    refused("not_independent", lambda: release(*evidence, revision=5, by=cover))
    evidence = (read("9", by=helper), read("0", CHLORINE, by=helper))
    # Blair read these while covering for Avery, so neither can release on them.
    for by in (own, releaser):
        refused("not_independent", lambda b=by: release(*evidence, revision=5, by=b))  # type: ignore[misc]
    # Nor can the person who reported the hold, even with somebody else's readings.
    record_hold(
        access, helper.subject, helper, uuid4(), LOOP,
        HoldRequest(
            device_id=WRITER, observed_at=datetime.now(UTC), policy_version="lab-1",
            kind="tds", value="61", unit="ppm", limit="50",
        ),
    )  # fmt: skip
    evidence = (read("9"), read("0", CHLORINE))
    refused("not_independent", lambda: release(*evidence, revision=5))
    # Even an unclear reading waits for its loop, so a release cannot miss it.
    with ThreadPoolExecutor(1) as pool:
        with admin.begin() as conn:
            conn.exec_driver_sql(
                "SELECT 1 FROM centre_loop" + AT + " FOR UPDATE", (*OWNER, LOOP)
            )
            waiting = pool.submit(read, "12", unit="mg/l")
            until(admin, 1)
        waiting.result(10)

    owner_sql(
        "UPDATE loop_hold SET release_event_id=%s"
        " WHERE loop_id=%s AND release_event_id IS NULL",
        key, LOOP,
    )  # fmt: skip

    # A reading over the limit that waits ahead of a release wins.
    evidence = (read("9"), read("0", CHLORINE))
    contact(6)
    with ThreadPoolExecutor(2) as pool:
        with admin.begin() as conn:
            conn.exec_driver_sql(
                "SELECT 1 FROM centre_loop" + AT + " FOR UPDATE", (*OWNER, LOOP)
            )
            ahead = pool.submit(read, "61")
            until(admin, 1)
            behind = pool.submit(release, *evidence, revision=5)
            until(admin, 2)
        ahead.result(10)
        refused("evidence_incomplete", lambda: behind.result(10))
    assert shown() == "held"
    refused("release_held", begin)
    outages(admin, runtime, access, nurse, helper, releaser, abroad, begin)
    print("Verified readings, reviews, holds and an authorised release on PostgreSQL.")


def outages(
    admin: Engine,
    runtime: Engine,
    access: Access,
    nurse: Binding,
    helper: Binding,
    releaser: Binding,
    abroad: Binding,
    begin: Callable[..., object],
) -> None:
    due = datetime.now(UTC) + timedelta(hours=4)

    def fault(
        by: Binding = nurse, owner: UUID = AVERY, key: UUID | None = None
    ) -> UUID:
        return open_fault(
            access, by.subject, by, key or uuid4(), OTHER_STATION,
            FaultRequest(
                observed_at=NOW, station_id=OTHER_STATION, reason="pump_alarm",
                owner_id=owner, due_at=due,
            ),
        ).result.fault_id  # fmt: skip

    def back(fault_id: UUID, by: Binding = nurse, key: UUID | None = None) -> bool:
        return return_asset(
            access, by.subject, by, key or uuid4(), fault_id,
            ReturnRequest(returned_at=NOW),
        ).created  # fmt: skip

    def out() -> bool:
        found = stations(access, nurse.subject, nurse, blocks, faulty)
        (state,) = {s.out_of_service for s in found if s.station_id == OTHER_STATION}
        # A fault says nothing about the water.
        assert {s.readiness for s in found if s.station_id == OTHER_STATION} == {
            "released"
        }
        return state

    begin(OTHER_LOOP, OTHER_STATION)
    assert not out()
    with admin.begin() as conn:
        # Known to the operator, but with no assignment here.
        conn.exec_driver_sql(
            """INSERT INTO principal (operator_id,id,issuer,subject)
               VALUES (%s,%s,'demo',%s)""",
            (PRIMARY.operator_id, OUTSIDER, str(OUTSIDER)),
        )
    refused("unknown_owner", lambda: fault(owner=uuid4()))
    # A colleague can own it, but nobody from another place.
    for_blair = fault(owner=BLAIR)
    refused("not_the_owner", lambda: back(for_blair))
    assert back(for_blair, helper)
    refused("unknown_owner", lambda: fault(owner=OUTSIDER))
    key = uuid4()
    assert fault(key=key) == key == fault(key=key)
    assert out()
    refused("station_out_of_service", lambda: begin(OTHER_LOOP, OTHER_STATION))
    refused("already_out_of_service", fault)
    listed = read_faults(access, nurse.subject, nurse)
    assert [(f.fault_id, f.owner_id, f.due_at) for f in listed.faults] == [
        (key, AVERY, due)
    ]
    # Only its owner, or a person who releases loops, returns it.
    refused("not_the_owner", lambda: back(key, helper))
    refused("not_found", lambda: back(uuid4()))
    with denied():
        read_faults(access, abroad.subject, nurse)
    assert read_faults(access, abroad.subject, abroad).faults == ()
    refused("not_found", lambda: back(key, abroad))
    returned = uuid4()
    assert back(key, key=returned) is True and back(key, key=returned) is False
    refused("already_returned", lambda: back(key))
    assert not out() and read_faults(access, nurse.subject, nurse).faults == ()
    begin(OTHER_LOOP, OTHER_STATION)
    again = fault()
    assert back(again, releaser)
    for sql, code in (
        ("UPDATE asset_fault SET reason='x'", "42501"),
        ("DELETE FROM asset_fault", "42501"),
    ):
        with denied(code), scoped_transaction(runtime, nurse.scope) as conn:
            conn.exec_driver_sql(sql)
    for sql in (
        "UPDATE asset_fault SET return_event_id=NULL",
        "UPDATE asset_fault SET owner_id=actor_id, reason='x'",
        "DELETE FROM asset_fault",
    ):
        with denied("23514"), admin.begin() as conn:
            conn.exec_driver_sql(sql)
    # A start that waits behind a fault sees it.
    with ThreadPoolExecutor(2) as pool:
        with admin.begin() as conn:
            conn.exec_driver_sql(
                "SELECT 1 FROM centre_station WHERE station_id=%s FOR UPDATE",
                (OTHER_STATION,),
            )
            ahead = pool.submit(fault)
            until(admin, 1)
            behind = pool.submit(begin, OTHER_LOOP, OTHER_STATION)
            until(admin, 2)
        ahead.result(10)
        refused("station_out_of_service", lambda: behind.result(10))


CALL = text(
    "SELECT public.release_loop(:event, :loop, 3, 2, ARRAY[]::uuid[], :proof, 'x')"
)


def evidence_ends(
    admin: Engine,
    read: Callable[..., UUID],
    shown: Callable[[], str],
    begin: Callable[[], object],
) -> None:
    """The release still runs in all of this. Only the readings change."""

    def stops() -> None:
        assert shown() == "stale"
        refused("release_stale", begin)

    def goes() -> None:
        assert shown() == "released"
        begin()

    # Received last, but read too long ago.
    read("12", ago=31)
    stops()
    read("12", ago=29)
    goes()
    # Unusable, however low or high the number is.
    for value, change in (("5000", {"unit": "mg/l"}), ("1", {"ago": -30})):
        read(value, **change)
        stops()
        read("12")
        goes()
    # A new policy judges the next start, not only the next release.
    policy(admin, 3, ("tds", "5", 30), ("chlorine", "0.1", 30))
    stops()
    read("5")
    goes()
    policy(admin, 4)
    stops()
    policy(admin, 5, ("tds", "50", 30), ("chlorine", "0.1", 30))
    goes()


def read_again(read: Callable[..., UUID], key: UUID) -> UUID:
    """The same key with other content is a conflict, never a second reading."""
    refused("command_conflict", lambda: read("12", key=key))
    return key


def until(admin: Engine, expected: int) -> None:
    deadline = datetime.now(UTC).timestamp() + 10
    while datetime.now(UTC).timestamp() < deadline:
        with admin.connect() as conn:
            if conn.exec_driver_sql(WAITING).scalar_one() >= expected:
                return
    raise AssertionError("The expected lock wait never happened")
