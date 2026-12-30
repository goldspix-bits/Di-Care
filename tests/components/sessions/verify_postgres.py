"""Exercise roster commits and session outcomes under real grants and locks."""

from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from functools import partial
from hashlib import sha256
from time import monotonic, sleep
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, Engine, event, text

from app.centre.guard.service import Start, StartDenied, start_within, stations
from app.events.service import read_receipt
from app.finance.contracts.pricing import ServiceDisposition
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope, scoped_transaction
from app.patients.keys import PatientKeys
from app.roster.preview import PreviewError
from app.sessions.contracts import (
    FinishRequest,
    OpenedSupply,
    RosterPage,
    SessionView,
    StartRequest,
    UndeliveredRequest,
)
from app.sessions.lifecycle import Refused, State
from app.sessions.service import (
    Changed,
    Committed,
    UnscannedStock,
    centre_day,
    commit_roster,
    finish_session,
    read_roster,
    read_session,
    record_undelivered,
    start_session,
)
from tools.ci.services.identity import (
    COVER,
    EXPIRED,
    PRIMARY,
    SECOND,
    SITE,
    SITE_ONLY,
    X,
    denied,
)

HEADER = b"source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
DAY = date(2026, 1, 5)
STATION, LOOP, POLICY, ITEM, LOT, RATE = (UUID(int=i) for i in range(901, 907))
TABLES = (
    "import_batch",
    "import_row",
    "external_booking",
    "care_session",
    "session_event",
    "service_disposition",
    "observation",
    "command_receipt",
    "event_outbox",
)


def roster(*rows: tuple[str, str, str]) -> bytes:
    return HEADER + b"".join(
        f"{key},{SITE},{DAY},{shift},{patient},HD,PAYER\n".encode()
        for key, shift, patient in rows
    )


SIX = roster(*((f"BK-{n}", "AM" if n < 4 else "PM", f"PT-{n}") for n in range(1, 7)))


def refused(code: str, call: Callable[[], object]) -> Refused:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return error
    raise AssertionError(f"Expected {code}")


def seed(admin: Engine) -> None:
    with admin.begin() as conn:
        conn.exec_driver_sql("""
            GRANT SELECT, INSERT ON public.external_booking, public.care_session,
                public.session_event, public.service_disposition TO scope_reader;
            GRANT UPDATE (state, version, station_id, loop_version)
                ON public.care_session TO scope_reader;
            GRANT SELECT ON public.stock_lot, public.serial_unit,
                public.service_rate TO scope_reader;
        """)
        for scope in (PRIMARY, SECOND, SITE_ONLY):
            owner = (scope.operator_id, scope.site_id, scope.entity_id)
            conn.exec_driver_sql(
                """INSERT INTO centre_loop
                    (operator_id,site_id,entity_id,loop_id,version,status,policy_id,
                     released_at,release_until,confirmed_version,confirmed_at,confirmed_until)
                    VALUES (%s,%s,%s,%s,1,'released',%s,now(),now()+interval '1 hour',
                            1,now(),now()+interval '1 hour')""",
                (*owner, LOOP, POLICY),
            )
            conn.exec_driver_sql(
                """INSERT INTO centre_station (operator_id,site_id,entity_id,station_id,loop_id)
                    VALUES (%s,%s,%s,%s,%s)""",
                (*owner, STATION, LOOP),
            )
        for scope in (PRIMARY, SECOND):
            conn.exec_driver_sql(
                """INSERT INTO stock_item (operator_id,site_id,entity_id,id,code,base_unit,actor_id)
                    VALUES (%s,%s,%s,%s,'SESSION-KIT','each',%s)""",
                (
                    scope.operator_id,
                    scope.site_id,
                    scope.entity_id,
                    ITEM,
                    scope.principal_id,
                ),
            )
        # The lot exists only for the first operator.
        conn.exec_driver_sql(
            """INSERT INTO stock_lot (operator_id,site_id,entity_key,id,item_id,lot_code,actor_id)
                VALUES (%s,%s,%s,%s,%s,'SESSION-LOT',%s)""",
            (
                PRIMARY.operator_id,
                PRIMARY.site_id,
                str(PRIMARY.entity_id),
                LOT,
                ITEM,
                PRIMARY.principal_id,
            ),
        )


def verify(admin: Engine, runtime: Engine) -> None:
    seed(admin)
    bindings = tuple(
        Binding(subject=str(scope.principal_id), role="capture", scope=scope)
        for scope in (
            PRIMARY,
            COVER,
            SECOND,
            SITE_ONLY,
            replace(COVER, assignment_id=EXPIRED),
        )
    )
    primary, cover, other_operator, site_only, expired = bindings
    access = Access(
        runtime, "demo", bindings, FixedRoles(), patients=PatientKeys(synthetic=True)
    )
    counter = iter(range(10_000, 20_000))

    def key() -> UUID:
        return UUID(int=next(counter))

    def now() -> datetime:
        return datetime.now(UTC)

    def counts() -> dict[str, int]:
        with admin.connect() as conn:
            return {
                table: conn.scalar(text(f"SELECT count(*) FROM {table}"))
                for table in TABLES
            }

    def grew(before: dict[str, int], **expected: int) -> None:
        after = counts()
        actual = {t: after[t] - before[t] for t in TABLES if after[t] != before[t]}
        assert actual == expected, actual

    def commit(
        content: bytes = SIX,
        command: UUID | None = None,
        binding: Binding = primary,
        source_date: date = DAY,
        occurred_at: datetime = datetime(2026, 1, 4, 12, tzinfo=UTC),
    ) -> Committed:
        return commit_roster(
            access,
            binding.subject,
            binding,
            command or key(),
            content,
            sha256(content).hexdigest(),
            source_date,
            occurred_at,
        )

    def start(
        session: SessionView,
        command: UUID | None = None,
        binding: Binding = primary,
        version: int | None = None,
        loop_version: int = 1,
        station: UUID = STATION,
        at: datetime | None = None,
    ) -> Changed:
        return start_session(
            access,
            binding.subject,
            binding,
            command or key(),
            session.session_id,
            version or session.version,
            StartRequest(
                occurred_at=at or now(),
                station_id=station,
                loop_id=LOOP,
                loop_version=loop_version,
                patient_confirmed=True,
            ),
        )

    def finish(
        session: SessionView,
        outcome: Any = "completed",
        reason: str | None = None,
        command: UUID | None = None,
        binding: Binding = primary,
        at: datetime | None = None,
        version: int | None = None,
        stock: Any = None,
    ) -> Changed:
        return finish_session(
            access,
            binding.subject,
            binding,
            command or key(),
            session.session_id,
            version or session.version,
            FinishRequest(occurred_at=at or now(), outcome=outcome, reason=reason),
            stock or UnscannedStock(),
        )

    def undelivered(
        session: SessionView,
        outcome: Any,
        opened: tuple[OpenedSupply, ...] = (),
        command: UUID | None = None,
        binding: Binding = primary,
        at: datetime | None = None,
    ) -> Changed:
        return record_undelivered(
            access,
            binding.subject,
            binding,
            command or key(),
            session.booking_id,
            session.version,
            UndeliveredRequest(
                occurred_at=at or now(),
                outcome=outcome,
                reason="patient_absent",
                opened=opened,
            ),
            UnscannedStock(),
        )

    def day(binding: Binding = primary, **options: Any) -> dict[str, SessionView]:
        page = read_roster(access, binding.subject, binding, DAY, **options)
        return {view.source_booking_id: view for view in page.sessions}

    # The day is the one at the centre. These two zones never share a date.
    zone = "UPDATE site SET timezone=%s WHERE operator_id=%s AND id=%s"
    days = []
    with admin.begin() as conn:
        old: str = conn.exec_driver_sql(
            "SELECT timezone FROM site WHERE operator_id=%s AND id=%s",
            (PRIMARY.operator_id, SITE),
        ).scalar_one()
    for name in ("Pacific/Kiritimati", "Etc/GMT+12", old):
        with admin.begin() as conn:
            conn.exec_driver_sql(zone, (name, PRIMARY.operator_id, SITE))
        earliest = datetime.now(ZoneInfo(name)).date()
        shown = centre_day(access, primary.subject, primary)
        assert earliest <= shown <= datetime.now(ZoneInfo(name)).date()
        days.append(shown)
    assert days[0] > days[1]

    # A booking imported before sessions existed still gets one draft.
    legacy = roster(("BK-LEGACY", "EV", "PT-1"))
    fingerprint = sha256(f'["{DAY}","EV","PT-1","HD","PAYER"]'.encode()).hexdigest()
    with admin.begin() as conn:
        conn.exec_driver_sql(
            """INSERT INTO external_booking
                (operator_id,site_id,entity_id,source,source_booking_id,fingerprint)
                VALUES (%s,%s,%s,'register','BK-LEGACY',%s)""",
            (PRIMARY.operator_id, SITE, X, fingerprint),
        )

    # Failure after any write leaves no trace.
    for table in (
        "import_batch",
        "import_row",
        "external_booking",
        "command_receipt",
        "observation",
        "event_outbox",
    ):
        rolled_back(runtime, table, lambda: commit(), counts)
    rolled_back(runtime, "care_session", lambda: commit(), counts, marker="WITH draft")

    before = counts()
    first_key, moment = key(), datetime(2026, 1, 4, 12, tzinfo=UTC)
    first = commit(command=first_key)
    assert first.created and first.result.bookings == 6
    grew(
        before,
        import_batch=1,
        import_row=6,
        external_booking=6,
        care_session=6,
        session_event=6,
        observation=1,
        command_receipt=1,
        event_outbox=1,
    )
    saved = counts()
    replay = commit(command=first_key)
    assert not replay.created and replay.result == first.result
    grew(saved)
    again = commit()
    assert again.created and again.result.batch == first.result.batch
    grew(saved, observation=1, command_receipt=1, event_outbox=1)
    refused("command_conflict", lambda: commit(legacy, first_key))
    refused(
        "command_conflict",
        lambda: commit(command=first_key, occurred_at=moment + timedelta(seconds=1)),
    )
    saved = counts()
    changed = roster(("BK-1", "PM", "PT-1"), ("BK-7", "AM", "PT-7"))
    error = refused("roster_rejected", lambda: commit(changed))
    assert error.fields == ("line_2.source_booking_id",)
    wrong_site = SIX.replace(str(SITE).encode(), b"elsewhere", 1)
    assert refused("roster_rejected", lambda: commit(wrong_site)).fields == (
        "line_2.site_code",
    )
    try:
        commit_roster(
            access, primary.subject, primary, key(), SIX, "0" * 64, DAY, moment
        )
    except PreviewError as mismatch:
        assert str(mismatch) == "checksum_mismatch"
    else:
        raise AssertionError("A changed file was accepted")
    grew(saved)
    commit(legacy)
    grew(
        saved,
        import_batch=1,
        import_row=1,
        care_session=1,
        session_event=1,
        observation=1,
        command_receipt=1,
        event_outbox=1,
    )

    sessions = day()
    assert sorted(sessions) == [
        "BK-1",
        "BK-2",
        "BK-3",
        "BK-4",
        "BK-5",
        "BK-6",
        "BK-LEGACY",
    ]
    assert {view.state.value for view in sessions.values()} == {"draft"}
    assert sessions["BK-1"].patient_id == sessions["BK-LEGACY"].patient_id
    assert sessions["BK-1"].patient_id != sessions["BK-2"].patient_id
    assert sorted(day(shift_code="AM")) == ["BK-1", "BK-2", "BK-3"]
    walked, cursor = [], None
    while True:
        page = read_roster(
            access, primary.subject, primary, DAY, cursor=cursor, limit=2
        )
        assert sum(page.counts.values()) == 7
        walked += [view.source_booking_id for view in page.sessions]
        cursor = page.next_cursor
        if cursor is None:
            break
    assert len(walked) == 7 and set(walked) == set(sessions)

    # Another scope sees nothing and may use the same source identifiers.
    for binding in (other_operator, site_only):
        assert day(binding) == {}
        for call in (
            lambda b=binding: read_session(
                access, b.subject, b, sessions["BK-1"].session_id
            ),
            lambda b=binding: start(sessions["BK-1"], binding=b),
            lambda b=binding: finish(sessions["BK-1"], binding=b),
            lambda b=binding: undelivered(sessions["BK-1"], "missed", binding=b),
        ):
            refused("not_found", call)
    with denied():
        day(expired)
    with denied():
        start_session(
            access,
            cover.subject,
            primary,
            key(),
            sessions["BK-1"].session_id,
            1,
            StartRequest(
                occurred_at=now(),
                station_id=STATION,
                loop_id=LOOP,
                loop_version=1,
                patient_confirmed=True,
            ),
        )
    foreign = commit(binding=other_operator)
    assert foreign.created and foreign.result.batch.id != first.result.batch.id
    assert (
        day(other_operator)["BK-1"].booking_id != sessions["BK-1"].booking_id
        and day(other_operator)["BK-1"].patient_id != sessions["BK-1"].patient_id
    )

    # A start needs the current release. Every refusal is distinct and writes nothing.
    one = sessions["BK-1"]

    def loop(change: str) -> None:
        with admin.begin() as conn:
            assert (
                conn.exec_driver_sql(
                    "UPDATE centre_loop SET version=version+1,"
                    + change
                    + """
                    WHERE operator_id=%s AND site_id=%s AND entity_id=%s AND loop_id=%s""",
                    (PRIMARY.operator_id, SITE, X, LOOP),
                ).rowcount
                == 1
            )

    def readiness() -> tuple[int, str]:
        (found,) = [
            s
            for s in stations(access, primary.subject, primary)
            if s.station_id == STATION
        ]
        return found.loop_version, found.readiness

    release = (
        "status='released',confirmed_version=version+1,"
        "confirmed_at=now(),confirmed_until=now()+interval '1 hour'"
    )
    saved = counts()
    assert readiness() == (1, "released")
    loop("status='held'")
    assert readiness() == (2, "held")
    assert refused("release_held", lambda: start(one, loop_version=2)).retry == "never"
    loop("status='unknown'")
    assert readiness() == (3, "unknown")
    refused("release_unknown", lambda: start(one, loop_version=3))
    loop("status='released'")
    assert readiness() == (4, "stale")
    refused("release_stale", lambda: start(one, loop_version=4))
    loop(release)
    assert readiness() == (5, "released")
    refused("release_stale", lambda: start(one, loop_version=4))
    refused("release_unknown", lambda: start(one, loop_version=5, station=POLICY))
    refused("stale_version", lambda: start(one, loop_version=5, version=2))
    refused("transition_not_allowed", lambda: finish(one))
    refused(
        "time_in_future",
        lambda: start(one, loop_version=5, at=now() + timedelta(minutes=10)),
    )
    grew(saved)
    for table in ("care_session", "session_event", "event_outbox"):
        rolled_back(
            runtime,
            table,
            lambda: start(one, loop_version=5),
            counts,
            marker="UPDATE public.care_session" if table == "care_session" else None,
        )

    started_key, started_at = key(), now()
    started = start(one, started_key, loop_version=5, at=started_at)
    assert started.created and started.result.session.state.value == "started"
    assert started.result.session.version == 2
    assert started.result.session.station_id == STATION
    assert started.result.session.loop_version == 5
    grew(saved, session_event=1, observation=1, command_receipt=1, event_outbox=1)

    # A hold after the start cannot stop the end. A lost reply is safe to repeat.
    loop("status='held'")
    assert not start(one, started_key, loop_version=5, at=started_at).created
    running = started.result.session
    refused(
        "reversed_times", lambda: finish(running, at=started_at - timedelta(minutes=1))
    )
    refused("transition_not_allowed", lambda: undelivered(running, "missed"))
    saved = counts()
    rolled_back(runtime, "service_disposition", lambda: finish(running), counts)
    ended_key, ended_at = key(), now()
    ended = finish(running, command=ended_key, at=ended_at)
    view = ended.result.session
    assert view.state.value == "completed" and view.version == 3
    assert view.disposition is not None
    assert view.disposition.model_dump(mode="json") == {
        "revision": 1,
        "status": "review",
        "ownership": None,
        "rate_revision": None,
        "review_reasons": ["missing_scan", "missing_rate"],
    }
    grew(
        saved,
        session_event=1,
        service_disposition=1,
        observation=1,
        command_receipt=1,
        event_outbox=1,
    )
    repeated = finish(running, command=ended_key, at=ended_at)
    assert not repeated.created and repeated.result == ended.result
    assert (
        read_receipt(access, primary.subject, primary, ended_key).accepted_at
        == ended.result.receipt.accepted_at
    )
    refused("session_ended", lambda: finish(running))
    refused("session_ended", lambda: undelivered(running, "cancelled"))
    refused(
        "command_conflict",
        lambda: finish(running, "shortened", "power_failure", ended_key, at=ended_at),
    )

    # Undelivered care records real waste and never a disposition.
    saved = counts()
    opened = OpenedSupply(line_id=key(), item_id=ITEM, lot_id=LOT, quantity="0.5")
    for wrong in (
        opened.model_copy(update={"lot_id": POLICY}),
        opened.model_copy(update={"item_id": POLICY}),
    ):
        refused(
            "unknown_lot",
            partial(undelivered, sessions["BK-2"], "cancelled", (wrong,)),
        )
    refused(
        "unknown_lot",
        lambda: undelivered(
            day(other_operator)["BK-2"], "cancelled", (opened,), binding=other_operator
        ),
    )
    # A labelled unit must be identified, and this command cannot name a serial.
    with admin.connect() as conn:
        labelled = conn.exec_driver_sql(
            """SELECT u.lot_id, l.item_id FROM serial_unit u
               JOIN stock_lot l ON (l.operator_id, l.site_id, l.entity_key, l.id)
                    = (u.operator_id, u.site_id, u.entity_key, u.lot_id)
               WHERE u.operator_id=%s AND u.entity_id=%s LIMIT 1""",
            (PRIMARY.operator_id, X),
        ).one()
    unnamed = OpenedSupply(
        line_id=key(), item_id=labelled.item_id, lot_id=labelled.lot_id, quantity="1"
    )
    refused(
        "serial_required",
        lambda: undelivered(sessions["BK-2"], "cancelled", (opened, unnamed)),
    )
    grew(saved)
    cancelled = undelivered(sessions["BK-2"], "cancelled", (opened,)).result.session
    assert cancelled.opened == (opened,) and cancelled.disposition is None
    missed = undelivered(sessions["BK-3"], "missed").result.session
    assert missed.opened == () and missed.disposition is None
    assert missed.reason == "patient_absent" and missed.started_at is None
    grew(saved, session_event=2, observation=2, command_receipt=2, event_outbox=2)

    # A second person at the same site may end a session, under their own name.
    loop(release)
    claimed = now() - timedelta(minutes=2)
    four = start(sessions["BK-4"], loop_version=7, at=claimed).result.session
    # The recorded start is when the release was checked, not the caller's time.
    assert four.started_at is not None
    assert four.started_at > claimed + timedelta(minutes=1)
    short = finish(four, "shortened", "power_failure", binding=cover).result.session
    assert short.state.value == "shortened" and short.reason == "power_failure"

    class Scanned(UnscannedStock):
        def ownership(
            self, conn: Connection, scope: Scope, session_id: UUID
        ) -> ServiceDisposition | None:
            return ServiceDisposition.BYO

    five = start(sessions["BK-5"], loop_version=7).result.session
    scanned = finish(five, stock=Scanned()).result.session.disposition
    assert scanned is not None and scanned.ownership is ServiceDisposition.BYO
    assert scanned.review_reasons == ("missing_rate",)

    # A release that expires while the write runs cancels that write.
    loop(
        release.replace(
            "confirmed_until=now()+interval '1 hour'",
            "confirmed_until=now()+interval '1 second'",
        )
    )
    try:
        with scoped_transaction(runtime, PRIMARY) as conn:
            start_within(
                conn,
                PRIMARY,
                Start(STATION, LOOP, 8),
                lambda current: current.exec_driver_sql("SELECT pg_sleep(1.2)"),
            )
    except StartDenied as expiry:
        assert expiry.readiness == "stale"
    else:
        raise AssertionError("An expired release allowed a start")
    loop(release)

    races(admin, access, primary, sessions["BK-6"], start, finish, commit, key)
    database_rules(admin, runtime, sessions)

    with admin.connect() as conn:
        # Independent totals: seven imported bookings and the raced one.
        assert conn.exec_driver_sql(
            """SELECT state, count(*) FROM care_session WHERE operator_id=%s AND site_id=%s
               AND entity_id=%s GROUP BY state ORDER BY state""",
            (PRIMARY.operator_id, SITE, X),
        ).all() == [
            ("cancelled", 1),
            ("completed", 3),
            ("draft", 2),
            ("missed", 1),
            ("shortened", 1),
        ]
        assert (
            conn.exec_driver_sql(
                """SELECT count(*) FROM care_session s FULL JOIN service_disposition d
                   ON d.session_id=s.id
                   WHERE (s.state IN ('completed','shortened')) IS DISTINCT FROM (d.id IS NOT NULL)"""
            ).scalar_one()
            == 0
        )
        assert conn.exec_driver_sql(
            "SELECT decision, count(*) FROM event_audit WHERE command_key=%s GROUP BY 1 ORDER BY 1",
            (ended_key,),
        ).all() == [("accepted", 1), ("denied", 1), ("redacted", 1), ("replayed", 1)]
    # The counts and the listed sessions describe the same moment.
    later = date(2026, 1, 6)

    def add(name: str) -> SessionView:
        content = HEADER + f"{name},{SITE},{later},AM,PT-9,HD,PAYER\n".encode()
        commit_roster(
            access, primary.subject, primary, key(), content,
            sha256(content).hexdigest(), later, now(),
        )  # fmt: skip
        (found,) = [
            view
            for view in read_roster(access, primary.subject, primary, later).sessions
            if view.source_booking_id == name
        ]
        return found

    draft = add("BK-20")
    read = partial(read_roster, access, primary.subject, primary, later)
    steady_roster(runtime, read, lambda: undelivered(draft, "cancelled"))
    steady_roster(runtime, read, lambda: add("BK-21"))
    print(
        "Verified roster commits, guarded starts, outcomes, waste, replay, races and isolation."
    )


def steady_roster(
    runtime: Engine, read: Callable[[], RosterPage], change: Callable[[], object]
) -> None:
    """Commit a change right after the first roster query of one read."""
    pending = True

    def inject(conn: Connection, cursor: Any, statement: str, *rest: Any) -> None:
        nonlocal pending
        if pending and "care_session s" in statement:
            pending = False
            with ThreadPoolExecutor(1) as pool:
                pool.submit(change).result(timeout=20)

    event.listen(runtime, "after_cursor_execute", inject)
    try:
        page = read()
    finally:
        event.remove(runtime, "after_cursor_execute", inject)
    assert not pending and page.next_cursor is None
    seen = {state: 0 for state in State} | Counter(v.state for v in page.sessions)
    assert page.counts == seen, (page.counts, seen)


def rolled_back(
    runtime: Engine,
    table: str,
    call: Callable[[], object],
    counts: Callable[[], dict[str, int]],
    marker: str | None = None,
) -> None:
    """Fail immediately after one write and confirm that nothing remains."""
    before, failed = counts(), False

    def inject(
        conn: Connection,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        nonlocal failed
        if statement.lstrip().startswith(marker or f"INSERT INTO public.{table}"):
            failed = True
            raise RuntimeError("Injected after database write")

    event.listen(runtime, "after_cursor_execute", inject)
    try:
        call()
    except RuntimeError as error:
        assert str(error) == "Injected after database write"
    else:
        raise AssertionError(f"Expected injected failure after {table}")
    finally:
        event.remove(runtime, "after_cursor_execute", inject)
    assert failed and counts() == before, table


def races(
    admin: Engine,
    access: Access,
    primary: Binding,
    draft: SessionView,
    start: Callable[..., Changed],
    finish: Callable[..., Changed],
    commit: Callable[..., Committed],
    key: Callable[[], UUID],
) -> None:
    def contend(holder: Connection, calls: list[Callable[[], object]]) -> list[object]:
        """Queue every call behind the holder's lock, then let them compete."""
        with ThreadPoolExecutor(max_workers=len(calls)) as pool:

            def settle(call: Callable[[], object]) -> object:
                try:
                    return call()
                except Refused as error:
                    return error.code

            pending = [pool.submit(settle, call) for call in calls]
            deadline = monotonic() + 10
            with admin.connect() as probe:
                probe.execution_options(isolation_level="AUTOCOMMIT")
                while probe.exec_driver_sql(
                    """SELECT count(*) FROM pg_stat_activity
                           WHERE datname=current_database() AND usename='scope_reader'
                             AND cardinality(pg_blocking_pids(pid)) > 0"""
                ).scalar_one() < len(calls):
                    assert monotonic() < deadline, "No lock wait observed"
                    sleep(0.02)
            holder.commit()
            return [future.result(timeout=10) for future in pending]

    lock = "SELECT 1 FROM care_session WHERE id=%s FOR UPDATE"
    at = datetime.now(UTC)
    with admin.connect() as holder:
        holder.exec_driver_sql(lock, (draft.session_id,))
        results = contend(
            holder,
            [
                lambda: start(draft, key(), loop_version=9, at=at),
                lambda: start(draft, key(), loop_version=9, at=at),
            ],
        )
    winners = [r for r in results if isinstance(r, Changed)]
    losers = [r for r in results if not isinstance(r, Changed)]
    assert len(winners) == 1 and losers == ["stale_version"]
    running = winners[0].result.session

    # The same request sent twice at once has one effect and one receipt.
    same, at = key(), datetime.now(UTC)
    with admin.connect() as holder:
        holder.exec_driver_sql(lock, (running.session_id,))
        both = contend(
            holder,
            [
                lambda: finish(running, command=same, at=at),
                lambda: finish(running, command=same, at=at),
            ],
        )
    assert all(isinstance(item, Changed) for item in both)
    assert sorted(item.created for item in both if isinstance(item, Changed)) == [
        False,
        True,
    ]
    assert (
        len(
            {
                item.result.receipt.accepted_at
                for item in both
                if isinstance(item, Changed)
            }
        )
        == 1
    )

    # Two people commit the same new file at once.
    content = roster(("BK-RACE", "EV", "PT-9"))
    with admin.connect() as holder:
        holder.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {
                "key": f"roster:{PRIMARY.operator_id}:{SITE}:{X}:register",
            },
        )
        files = contend(holder, [lambda: commit(content), lambda: commit(content)])
    assert all(isinstance(item, Committed) for item in files)
    assert (
        len({item.result.batch.id for item in files if isinstance(item, Committed)})
        == 1
    )


def database_rules(
    admin: Engine, runtime: Engine, sessions: dict[str, SessionView]
) -> None:
    """The database refuses what the service never attempts."""
    done, dropped = sessions["BK-1"].session_id, sessions["BK-3"].session_id
    legacy = sessions["BK-LEGACY"].session_id
    owner = (PRIMARY.operator_id, SITE, X)
    for table in ("session_event", "service_disposition"):
        for statement in (
            f"UPDATE {table} SET operator_id=operator_id",
            f"DELETE FROM {table}",
        ):
            with denied("55000"), admin.begin() as conn:
                conn.exec_driver_sql(statement)
    for change in (
        "state='started',version=version+1 WHERE id=%s",
        "version=version+1,patient_ref=gen_random_uuid() WHERE id=%s",
    ):
        for target in (done, legacy):
            with denied("23514"), admin.begin() as conn:
                conn.exec_driver_sql("UPDATE care_session SET " + change, (target,))
    disposition = """INSERT INTO service_disposition
        (operator_id,site_id,entity_id,session_id,revision,rate_revision,ownership,
         status,review_reasons,actor_id)
        VALUES (%s,%s,%s,%s,2,%s,%s,%s,CAST(%s AS text[]),%s)"""
    rate = """INSERT INTO service_rate
        (operator_id,site_id,entity_id,setting_code,payer_code,contract_code,package_code,
         service_code,effective_from,amount_minor,currency,rate_revision,mapping_revision,
         package_version,disposition)
        VALUES (%s,%s,%s,'session','P','C','K',%s,'2026-01-01',100,'INR',%s,%s,1,'FIRST')"""
    other_rate = UUID(int=907)
    with admin.begin() as conn:
        conn.exec_driver_sql(rate, (*owner, "HD", RATE, RATE))
        conn.exec_driver_sql(
            rate, (PRIMARY.operator_id, SITE, UUID(int=6), "HD", other_rate, RATE)
        )
    actor = PRIMARY.principal_id
    for values, code in (
        # Undelivered care, a rate of another entity, and a rate for another use.
        ((dropped, None, None, "review", "{missing_scan,missing_rate}"), "23514"),
        ((done, other_rate, "FIRST", "confirmed", "{}"), "23503"),
        ((done, RATE, "BYO", "confirmed", "{}"), "23503"),
        ((done, None, "FIRST", "confirmed", "{}"), "23514"),
        ((done, None, None, "review", "{missing_rate}"), "23514"),
    ):
        with denied(code), admin.begin() as conn:
            conn.exec_driver_sql(disposition, (*owner, *values, actor))
    with scoped_transaction(runtime, PRIMARY) as conn:
        conn.exec_driver_sql(
            disposition, (*owner, done, RATE, "FIRST", "confirmed", "{}", actor)
        )
    # Row security refuses another scope and another author.
    draft = """INSERT INTO session_event
        (operator_id,site_id,entity_id,session_id,ordinal,kind,event_id,observed_at,reason,actor_id)
        VALUES (%s,%s,%s,%s,9,'missed',%s,now(),'patient_absent',%s)"""
    with admin.connect() as conn:
        used: UUID = conn.exec_driver_sql(
            "SELECT event_id FROM session_event WHERE session_id=%s", (legacy,)
        ).scalar_one()
        foreign: UUID = conn.exec_driver_sql(
            """SELECT event_id FROM observation WHERE operator_id=%s AND entity_id IS NULL
               LIMIT 1""",
            (PRIMARY.operator_id,),
        ).scalar_one()
    for params, code in (
        ((*owner, legacy, used, COVER.principal_id), "42501"),
        ((PRIMARY.operator_id, SITE, None, legacy, used, actor), "23503"),
        ((*owner, legacy, foreign, actor), "23503"),
    ):
        with denied(code), scoped_transaction(runtime, PRIMARY) as conn:
            conn.exec_driver_sql(draft, params)
    with denied("42501"), scoped_transaction(runtime, PRIMARY) as conn:
        conn.exec_driver_sql("UPDATE care_session SET patient_ref=gen_random_uuid()")
    with runtime.connect() as conn:
        for table in ("care_session", "session_event", "service_disposition"):
            assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0
