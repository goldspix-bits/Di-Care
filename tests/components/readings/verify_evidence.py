"""Prove that only current readings within the current limits let a session start."""

from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.centre.guard.service import stations
from app.centre.readings.contracts import LoopView, ReadingRequest
from app.centre.readings.service import read_loop, record_reading
from app.centre.writer.service import blocks, ends
from app.identity.access import Access, Binding, FixedRoles
from app.patients.keys import PatientKeys
from app.sessions.contracts import StartRequest
from app.sessions.lifecycle import Refused
from app.sessions.service import read_roster, start_session
from tools.ci.services.identity import PRIMARY

LOOP, STATION, POLICY, TDS, CHLORINE = (UUID(int=i) for i in range(27_001, 27_006))
OWNER = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)
# The proof of readings left drafts on this day.
DAY = date(2026, 6, 1)


def verify(admin: Engine, runtime: Engine) -> None:
    nurse = Binding(subject=str(PRIMARY.principal_id), role="capture", scope=PRIMARY)
    releaser = Binding(subject=str(PRIMARY.principal_id), role="release", scope=PRIMARY)
    access = Access(
        runtime,
        "demo",
        (nurse, releaser),
        FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )
    with admin.begin() as conn:
        conn.exec_driver_sql(
            """INSERT INTO centre_loop
                (operator_id,site_id,entity_id,loop_id,version,status,policy_id,
                 released_at,release_until,confirmed_version,confirmed_at,confirmed_until)
                VALUES (%s,%s,%s,%s,1,'released',%s,now(),now()+interval '1 hour',
                        1,now(),now()+interval '1 hour')""",
            (*OWNER, LOOP, POLICY),
        )
        conn.exec_driver_sql(
            """INSERT INTO centre_station (operator_id,site_id,entity_id,station_id,loop_id)
               VALUES (%s,%s,%s,%s,%s)""",
            (*OWNER, STATION, LOOP),
        )
        for meter, kind in ((TDS, "tds"), (CHLORINE, "chlorine")):
            conn.exec_driver_sql(
                """INSERT INTO asset_meter (operator_id,site_id,entity_id,id,asset_id,
                       asset_kind,loop_id,kind,unit,revision,cumulative)
                   VALUES (%s,%s,%s,%s,%s,'loop',%s,%s,'ppm',1,false)""",
                (*OWNER, meter, LOOP, LOOP, kind),
            )

    def policy(revision: int, *checks: tuple[str, str]) -> None:
        with admin.begin() as conn:
            conn.exec_driver_sql(
                """INSERT INTO loop_policy (operator_id,site_id,entity_id,id,loop_id,
                       revision,release_minutes) VALUES (%s,%s,%s,%s,%s,%s,60)""",
                (*OWNER, uuid4(), LOOP, revision),
            )
            for kind, maximum in checks:
                conn.exec_driver_sql(
                    """INSERT INTO loop_check (operator_id,site_id,entity_id,loop_id,
                           revision,kind,unit,maximum,max_age_minutes)
                       VALUES (%s,%s,%s,%s,%s,%s,'ppm',%s,30)""",
                    (*OWNER, LOOP, revision, kind, maximum),
                )

    def read(value: str, meter: UUID = TDS, unit: str = "ppm", ago: float = 0) -> None:
        at = datetime.now(UTC) - timedelta(minutes=ago)
        request = ReadingRequest(meter_id=meter, value=value, unit=unit, captured_at=at)
        done = record_reading(access, nurse.subject, nurse, uuid4(), request)
        assert done.result.held is False

    drafts = iter(
        [
            session
            for session in read_roster(
                access, nurse.subject, nurse, DAY, None, None, 100
            ).sessions
            if session.state == "draft"
        ]
    )
    started: list[UUID] = []

    def begin() -> None:
        draft = next(drafts)
        request = StartRequest(
            occurred_at=datetime.now(UTC), station_id=STATION, loop_id=LOOP,
            loop_version=1, patient_confirmed=True,
        )  # fmt: skip
        start_session(
            access, nurse.subject, nurse, uuid4(), draft.session_id, draft.version, request
        )  # fmt: skip
        started.append(draft.session_id)

    def view(by: Binding = nurse) -> LoopView:
        return read_loop(access, by.subject, by, LOOP)

    def shown() -> set[str]:
        listed = stations(access, nurse.subject, nurse, blocks)
        return {s.readiness for s in listed if s.loop_id == LOOP} | {view().readiness}

    def left() -> int | None:
        """Seconds until a start needs something new. Both pages say the same."""
        listed = stations(access, nurse.subject, nurse, blocks, ends=ends)
        (station,) = (s.ready_for_seconds for s in listed if s.loop_id == LOOP)
        loop = view().ready_for_seconds
        assert (station is None) == (loop is None)
        assert station is None or loop is not None and abs(station - loop) <= 1
        return loop

    def goes() -> None:
        assert shown() == {"released"}
        begin()

    def stops() -> None:
        assert shown() == {"stale"}
        try:
            begin()
        except Refused as error:
            assert error.code == "release_stale", error.code
        else:
            raise AssertionError("A start was accepted")

    # The release is valid during all of this. Without a policy nothing is judged.
    goes()
    seconds = left()
    assert seconds is not None and 3_000 < seconds <= 3_600
    policy(1, ("tds", "50"), ("chlorine", "0.1"))
    stops()
    assert left() is None
    read("12")
    stops()
    read("0", CHLORINE)
    goes()
    # Received last, but taken too long ago.
    read("12", ago=31)
    stops()
    read("12", ago=29)
    goes()
    seconds = left()
    assert seconds is not None and 0 < seconds <= 60
    # A device that was never heard says nothing, and no start can rely on it.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            """INSERT INTO writer_contact (operator_id,site_id,entity_id,loop_id,
                   device_id) VALUES (%s,%s,%s,%s,%s)""",
            (*OWNER, LOOP, uuid4()),
        )
    assert shown() == {"unknown"} and left() is None
    # It is heard, and for ten seconds more. The database itself sets this time.
    with admin.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE writer_contact DISABLE TRIGGER USER")
        conn.exec_driver_sql(
            """UPDATE writer_contact SET sequence=1, last_seen_at=now(),
                   lease_until=now()+interval '10 seconds' WHERE loop_id=%s""",
            (LOOP,),
        )
        conn.exec_driver_sql("ALTER TABLE writer_contact ENABLE TRIGGER USER")
    assert shown() == {"released"}
    seconds = left()
    assert seconds is not None and 0 <= seconds <= 10
    with admin.begin() as conn:
        conn.exec_driver_sql("DELETE FROM writer_contact WHERE loop_id = %s", (LOOP,))
    # An unusable reading stops starts, whatever its number is.
    for value, unit, ago in (("5000", "mg/l", 0), ("1", "ppm", -30)):
        read(value, unit=unit, ago=ago)
        stops()
        read("12")
        goes()
    # New limits judge the next start, not only the next release.
    policy(2, ("tds", "5"), ("chlorine", "0.1"))
    stops()
    read("5")
    goes()
    policy(3)
    stops()

    # Staff see who is on the loop. The person who releases it does not.
    running = view().running
    assert running is not None
    assert {one.session_id for one in running} == set(started)
    assert all(
        one.station_id == STATION and one.patient_ref and one.source_booking_id
        for one in running
    )
    assert view(releaser).running is None
    print("Verified that every start is judged by current readings and limits.")
