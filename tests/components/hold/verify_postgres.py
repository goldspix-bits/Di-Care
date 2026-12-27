"""Prove durable holds and writer contact against real session starts."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime
from hashlib import sha256
from uuid import UUID

from sqlalchemy import Connection, Engine, text

from app.centre.guard.service import stations
from app.centre.writer.contracts import ContactRequest, ContactResult, HoldRequest
from app.centre.writer.service import blocks, record_hold, renew_contact
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope, scoped_transaction
from app.patients.keys import PatientKeys
from app.sessions.contracts import StartRequest
from app.sessions.lifecycle import Refused
from app.sessions.service import commit_roster, read_roster, start_session
from tools.ci.services.identity import PRIMARY, SECOND, SITE, SITE_ONLY, denied

LOOP, OTHER_LOOP, STATION, OTHER_STATION, POLICY = (
    UUID(int=i) for i in range(15_001, 15_006)
)
WRITER, SPARE = UUID(int=15_010), UUID(int=15_011)
DAY = date(2026, 5, 4)
HEADER = b"source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
OWNER = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)
WAITING = """SELECT count(*) FROM pg_stat_activity
    WHERE datname = current_database() AND wait_event_type = 'Lock'"""
AT = " WHERE operator_id=%s AND site_id=%s AND entity_id=%s AND loop_id=%s"


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def seed(admin: Engine) -> None:
    with admin.begin() as conn:
        conn.exec_driver_sql("""
            GRANT SELECT, INSERT ON public.import_batch, public.import_row,
                public.external_booking, public.care_session, public.session_event,
                public.service_disposition, public.observation,
                public.command_receipt TO scope_reader;
            GRANT INSERT ON public.event_audit, public.event_outbox TO scope_reader;
            GRANT UPDATE (state, version, station_id, loop_version)
                ON public.care_session TO scope_reader;
            GRANT SELECT, UPDATE (operator_id)
                ON public.centre_loop, public.centre_station TO scope_reader;
            GRANT SELECT, INSERT ON public.loop_hold TO scope_reader;
            GRANT SELECT, UPDATE (sequence, pending) ON public.writer_contact TO scope_reader;
        """)
        for scope in (PRIMARY, SECOND, SITE_ONLY):
            owner = (scope.operator_id, scope.site_id, scope.entity_id)
            for loop, station in ((LOOP, STATION), (OTHER_LOOP, OTHER_STATION)):
                conn.exec_driver_sql(
                    """INSERT INTO centre_loop
                        (operator_id,site_id,entity_id,loop_id,version,status,policy_id,
                         released_at,release_until,confirmed_version,confirmed_at,confirmed_until)
                        VALUES (%s,%s,%s,%s,1,'released',%s,now(),now()+interval '1 hour',
                                1,now(),now()+interval '1 hour')""",
                    (*owner, loop, POLICY),
                )
                conn.exec_driver_sql(
                    """INSERT INTO centre_station
                        (operator_id,site_id,entity_id,station_id,loop_id)
                        VALUES (%s,%s,%s,%s,%s)""",
                    (*owner, station, loop),
                )


def verify(admin: Engine, runtime: Engine) -> None:
    seed(admin)
    primary, other_operator, site_only = (
        Binding(subject=str(s.principal_id), role="capture", scope=s)
        for s in (PRIMARY, SECOND, SITE_ONLY)
    )
    access = Access(
        runtime,
        "demo",
        (primary, other_operator, site_only),
        FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )
    keys = iter(range(15_100, 15_900))

    def key() -> UUID:
        return UUID(int=next(keys))

    content = HEADER + b"".join(
        f"HOLD-{n},{SITE},{DAY},AM,HOLD-PT-{n},HD,PAYER\n".encode() for n in range(30)
    )
    commit_roster(
        access, primary.subject, primary, key(), content, sha256(content).hexdigest(),
        DAY, datetime(2026, 5, 3, 12, tzinfo=UTC),
    )  # fmt: skip
    drafts = iter(
        read_roster(access, primary.subject, primary, DAY, None, None, 100).sessions
    )

    def begin(loop: UUID = LOOP, station: UUID = STATION) -> object:
        draft = next(drafts)
        return start_session(
            access, primary.subject, primary, key(), draft.session_id, draft.version,
            StartRequest(
                occurred_at=datetime.now(UTC), station_id=station, loop_id=loop,
                loop_version=1, patient_confirmed=True,
            ),
        )  # fmt: skip

    def hold(
        loop: UUID = LOOP, command: UUID | None = None, binding: Binding = primary
    ) -> tuple[UUID, bool]:
        done = record_hold(
            access, binding.subject, binding, command or key(), loop,
            HoldRequest(
                device_id=WRITER, observed_at=datetime(2026, 5, 4, 6, tzinfo=UTC),
                policy_version="lab-1", kind="tds", value="61", unit="ppm", limit="50",
            ),
        )  # fmt: skip
        return done.result.hold_id, done.created

    def contact(
        sequence: int,
        pending: int = 0,
        device: UUID = WRITER,
        loop: UUID = LOOP,
        holds: tuple[UUID, ...] = (),
        binding: Binding = primary,
    ) -> ContactResult:
        return renew_contact(
            access, binding.subject, binding, loop,
            ContactRequest(
                device_id=device, sequence=sequence, pending=pending, holds=holds
            ),
        )  # fmt: skip

    def shown(loop: UUID = LOOP) -> str:
        found = stations(access, primary.subject, primary, blocks)
        (state,) = {s.readiness for s in found if s.loop_id == loop}
        return state

    def owner_sql(sql: str, *params: object) -> None:
        with admin.begin() as conn:
            conn.exec_driver_sql(sql, params)

    # Without a designated writer or a hold, starts work as before the upgrade.
    assert shown() == "released"
    begin()
    refused("writer_not_designated", lambda: contact(1))

    # A designated writer that has never reported leaves the loop unknown.
    owner_sql(
        """INSERT INTO writer_contact (operator_id,site_id,entity_id,loop_id,device_id)
           VALUES (%s,%s,%s,%s,%s)""",
        *OWNER, LOOP, WRITER,
    )  # fmt: skip
    assert shown() == "unknown" and shown(OTHER_LOOP) == "released"
    refused("release_unknown", begin)
    begin(OTHER_LOOP, OTHER_STATION)
    refused("writer_not_designated", lambda: contact(1, device=SPARE))
    refused("release_unknown", begin)
    answer = contact(1)
    assert answer.readiness == "released" and answer.lease_until is not None
    assert 0 < (answer.lease_until - answer.checked_at).total_seconds() <= 30
    begin()

    # A delayed or repeated report cannot renew the lease.
    refused("stale_contact", lambda: contact(1))
    # Work waiting on the device may include a hold, so contact ends at once.
    assert contact(2, pending=1).readiness == "unknown"
    refused("release_unknown", begin)
    refused("stale_contact", lambda: contact(1))
    assert contact(3).readiness == "released"

    with denied("23514"), scoped_transaction(runtime, PRIMARY) as conn:
        conn.exec_driver_sql("UPDATE writer_contact SET sequence=2")
    # The runtime can report, but it cannot appoint itself or set its own lease.
    for column in ("device_id=device_id", "lease_until=now()+interval '1 day'"):
        with denied("42501"), scoped_transaction(runtime, PRIMARY) as conn:
            conn.exec_driver_sql(f"UPDATE writer_contact SET {column}")
    # Losing contact stops starts without anybody recording it.
    owner_sql("ALTER TABLE writer_contact DISABLE TRIGGER USER")
    owner_sql(
        "UPDATE writer_contact SET lease_until=now()-interval '1 second'" + AT,
        *OWNER, LOOP,
    )  # fmt: skip
    owner_sql("ALTER TABLE writer_contact ENABLE TRIGGER USER")
    assert shown() == "unknown"
    refused("release_unknown", begin)
    assert contact(4).readiness == "released"
    # A replacement writer must report before anybody can start.
    owner_sql("UPDATE writer_contact SET device_id=%s" + AT, SPARE, *OWNER, LOOP)
    assert shown() == "unknown"
    refused("writer_not_designated", lambda: contact(5))
    assert contact(1, device=SPARE).readiness == "released"
    owner_sql("UPDATE writer_contact SET device_id=%s" + AT, WRITER, *OWNER, LOOP)
    contact(1)

    # A hold blocks every start on its loop, and only there. A retry adds nothing.
    first = key()
    assert hold(command=first) == (first, True)
    assert hold(command=first) == (first, False)
    assert shown() == "held" and shown(OTHER_LOOP) == "released"
    refused("release_held", begin)
    begin(OTHER_LOOP, OTHER_STATION)
    # Renewed contact and an empty queue never clear it.
    answer = contact(2, holds=(first, UUID(int=15_999)))
    assert answer.readiness == "held" and answer.released == ()
    refused("release_held", begin)
    refused("unknown_loop", lambda: hold(loop=UUID(int=15_998)))
    refused("unknown_loop", lambda: contact(1, loop=UUID(int=15_998)))

    # The runtime cannot clear, change or remove a hold.
    for sql in (
        "UPDATE loop_hold SET release_event_id=id",
        "DELETE FROM loop_hold",
        "UPDATE centre_loop SET status='released'",
    ):
        with denied("42501"), scoped_transaction(runtime, PRIMARY) as conn:
            conn.exec_driver_sql(sql)
    # Even the owner can only close it once, with an accepted event.
    with denied("23514"), admin.begin() as conn:
        conn.exec_driver_sql("UPDATE loop_hold SET policy_version='lab-2'")
    with denied("23514"), admin.begin() as conn:
        conn.exec_driver_sql("DELETE FROM loop_hold")
    with denied("23503"), admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE loop_hold SET release_event_id=%s WHERE id=%s", (POLICY, first)
        )

    # Two holds are open. Closing one leaves the loop held.
    second, _ = hold()
    release, _ = hold(OTHER_LOOP)
    close = "UPDATE loop_hold SET release_event_id=%s WHERE operator_id=%s AND id=%s"
    owner_sql(close, release, PRIMARY.operator_id, first)
    with denied("23514"), admin.begin() as conn:
        conn.exec_driver_sql(close, (second, PRIMARY.operator_id, first))
    answer = contact(3, holds=(first, second))
    assert answer.readiness == "held" and answer.released == (first,)
    refused("release_held", begin)
    owner_sql(close, release, PRIMARY.operator_id, second)
    assert contact(4, holds=(first, second)).released == (first, second)
    begin()

    # Other scopes with the same loop identifier see and change nothing.
    for other in (other_operator, site_only):
        with scoped_transaction(runtime, other.scope) as conn:
            for table in ("loop_hold", "writer_contact"):
                assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0
        refused("writer_not_designated", lambda b=other: contact(9, binding=b))  # type: ignore[misc]
    hold(binding=site_only)
    assert shown() == "released"
    with denied("42501"), scoped_transaction(runtime, PRIMARY) as conn:
        insert(conn, replace(PRIMARY, entity_id=None), first)

    # The site replaces the writer while a report from the old one waits.
    with ThreadPoolExecutor(1) as pool:
        with admin.begin() as conn:
            conn.exec_driver_sql(
                "UPDATE writer_contact SET device_id=%s" + AT, (SPARE, *OWNER, LOOP)
            )
            late = pool.submit(contact, 5)
            until(admin, WAITING, 1)
        refused("writer_not_designated", lambda: late.result(10))
    assert shown() == "unknown"
    owner_sql("UPDATE writer_contact SET device_id=%s" + AT, WRITER, *OWNER, LOOP)
    contact(4)

    race(admin, begin, hold, lambda: contact(5, pending=1))
    print("Verified durable holds and writer contact on PostgreSQL.")


def insert(conn: Connection, scope: Scope, event: UUID) -> None:
    conn.exec_driver_sql(
        """INSERT INTO loop_hold (operator_id,site_id,entity_id,id,loop_id,
               policy_version,actor_id) VALUES (%s,%s,%s,%s,%s,'lab-1',%s)""",
        (scope.operator_id, scope.site_id, scope.entity_id, event, LOOP,
         scope.principal_id),
    )  # fmt: skip


def race(
    admin: Engine,
    begin: Callable[[], object],
    hold: Callable[[], object],
    lose: Callable[[], object],
) -> None:
    """A start that waits behind a hold or lost contact must see it afterwards."""

    def queued(first: Callable[[], object], code: str) -> None:
        with ThreadPoolExecutor(2) as pool:
            with admin.begin() as conn:
                conn.exec_driver_sql(
                    "SELECT 1 FROM centre_loop" + AT + " FOR UPDATE", (*OWNER, LOOP)
                )
                ahead = pool.submit(first)
                until(admin, WAITING, 1)
                behind = pool.submit(begin)
                until(admin, WAITING, 2)
            ahead.result(10)
            refused(code, lambda: behind.result(10))

    queued(lose, "release_unknown")
    queued(hold, "release_held")


def until(admin: Engine, sql: str, expected: int) -> None:
    deadline = datetime.now(UTC).timestamp() + 10
    while datetime.now(UTC).timestamp() < deadline:
        with admin.connect() as conn:
            if conn.exec_driver_sql(sql).scalar_one() >= expected:
                return
    raise AssertionError("The expected lock wait never happened")
