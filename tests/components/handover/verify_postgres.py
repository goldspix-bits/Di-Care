"""Check one shift with 18 bookings, 17 stations and 16 kits, and hand it over."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from time import sleep
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, text
from sqlalchemy.event import listen, remove

from app.centre.handover import rules, service
from app.centre.handover.contracts import (
    CheckRequest,
    CloseTaskRequest,
    ShiftReadiness,
    StaffCount,
    TaskRequest,
)
from app.centre.handover.service import close_task, read_shift, record_check
from app.centre.outages.contracts import FaultRequest, ReturnRequest
from app.centre.outages.service import faulty, open_fault, return_asset
from app.centre.readings.contracts import ReadingRequest
from app.centre.readings.service import record_reading
from app.centre.writer.service import ends
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope, scoped_transaction
from app.patients.keys import PatientKeys
from app.sessions.lifecycle import Refused
from app.sessions.service import commit_roster, read_roster
from app.stock.availability.contracts import ReserveRequest
from app.stock.availability.service import reserve
from app.stock.catalogue.service import Catalogue
from tools.ci.services.identity import (
    AVERY,
    BLAIR,
    PRIMARY,
    REGION,
    SECOND,
    denied,
)

# A site of its own, because the shift counts every station and session there.
SHIFT_SITE = UUID(int=90_900)
HERE = Scope(PRIMARY.operator_id, AVERY, SHIFT_SITE, None, UUID(int=90_901))
OWNER = (HERE.operator_id, HERE.site_id)
DAY, SHIFT = date(2026, 9, 7), "AM"
HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
LOOP, METER, RECIPE, TUBING, SALINE, SPARE_LOT = (
    UUID(int=90_000 + n) for n in range(1, 7)
)
OLD_ITEM, OLD_RECIPE = UUID(int=90_007), UUID(int=90_008)
LOTS = {TUBING: UUID(int=90_021), SALINE: UUID(int=90_022)}
STATIONS = [UUID(int=90_100 + n) for n in range(18)]
DUE = datetime.now(UTC) + timedelta(hours=6)


def refused(code: str, call: Callable[[], object]) -> Refused:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return error
    raise AssertionError(f"Expected {code}")


def seed(admin: Engine, runtime: Engine) -> None:
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("""
            GRANT SELECT, INSERT ON public.shift_check TO scope_reader;
            GRANT SELECT, INSERT, UPDATE (closed_event_id, outcome)
                ON public.handover_task TO scope_reader
        """)
        run(
            "INSERT INTO site VALUES (%s,%s,%s,%s,'UTC')",
            (*OWNER, REGION, str(SHIFT_SITE)),
        )
        for grant, relation in (
            (HERE.assignment_id, "capture"),
            (UUID(int=90_902), "warehouse"),
        ):
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,NULL,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (OWNER[0], grant, AVERY, SHIFT_SITE, relation),
            )
        run(
            """INSERT INTO centre_loop (operator_id,site_id,loop_id,version,status,
               policy_id,released_at,release_until,confirmed_version,confirmed_at,
               confirmed_until) VALUES (%s,%s,%s,1,'released',%s,now(),
               now()+interval '1 hour',1,now(),now()+interval '1 hour')""",
            (*OWNER, LOOP, uuid4()),
        )
        for station in STATIONS:
            run(
                """INSERT INTO centre_station (operator_id,site_id,station_id,loop_id)
                   VALUES (%s,%s,%s,%s)""",
                (*OWNER, station, LOOP),
            )
        run(
            """INSERT INTO asset_meter VALUES (%s,%s,NULL,DEFAULT,%s,%s,'loop',%s,'tds',
                   'ppm',1,false)""",
            (*OWNER, METER, LOOP, LOOP),
        )
        run(
            "INSERT INTO loop_policy VALUES (%s,%s,NULL,DEFAULT,%s,%s,1,60)",
            (*OWNER, uuid4(), LOOP),
        )
        run(
            "INSERT INTO loop_check VALUES (%s,%s,NULL,DEFAULT,%s,1,'tds','ppm',50,30)",
            (*OWNER, LOOP),
        )
    receive(runtime, TUBING, LOTS[TUBING], "16", 0)
    # Plenty of saline, so the tubing decides. One kit needs half a bag.
    receive(runtime, SALINE, LOTS[SALINE], "40", 1)
    Catalogue(runtime).add_recipe(
        HERE, RECIPE, "SHIFT-KIT", 1,
        [(UUID(int=90_051), TUBING, "1"), (UUID(int=90_052), SALINE, "0.5")],
    )  # fmt: skip


def receive(
    runtime: Engine,
    item: UUID,
    lot: UUID,
    quantity: str,
    n: int,
    expiry: date = date(2099, 1, 1),
) -> None:
    catalogue, base = Catalogue(runtime), 90_200 + n * 10
    if n < 2 or item == OLD_ITEM:
        catalogue.add_item(HERE, item, f"SHIFT-{item.int}", "each")
        catalogue.add_conversion(HERE, UUID(int=item.int + 500), item, 1, "each", "1")
    catalogue.receive(
        HERE, UUID(int=base + 1), "supplier", f"SHIFT-GRN-{n}", UUID(int=base + 2),
        item, UUID(int=item.int + 500), quantity, lot, f"SHIFT-LOT-{n}",
        expiry, UUID(int=base + 3),
    )  # fmt: skip


def verify(admin: Engine, runtime: Engine) -> None:
    seed(admin, runtime)
    nurse = Binding(subject=str(AVERY), role="capture", scope=HERE)
    manager = Binding(subject=str(AVERY), role="manager", scope=HERE)
    billing = Binding(subject=str(AVERY), role="billing", scope=HERE)
    abroad = Binding(subject=str(BLAIR), role="capture", scope=SECOND)
    entity = Binding(subject=str(AVERY), role="capture", scope=PRIMARY)

    def access(by: Binding) -> tuple[Access, str, Binding]:
        return (
            Access(
                runtime,
                "demo",
                (by,),
                FixedRoles(),
                patients=PatientKeys(synthetic=True),
            ),
            by.subject,
            by,
        )

    def now() -> datetime:
        return datetime.now(UTC)

    def look(by: Binding = manager, recipe: UUID | None = RECIPE) -> ShiftReadiness:
        return read_shift(*access(by), DAY, SHIFT, recipe)

    def gap(reason: str, owner: UUID = AVERY, **change: Any) -> TaskRequest:
        given = dict(kind="gap", reason=reason, owner_id=owner, due_at=DUE)
        return TaskRequest.model_validate({**given, **change})

    def check(
        previous: int,
        *tasks: TaskRequest,
        staff: tuple[int, int] | None = (6, 6),
        key: UUID | None = None,
        recipe: UUID | None = RECIPE,
        by: Binding = manager,
    ) -> ShiftReadiness:
        count = None if staff is None else StaffCount(present=staff[0], needed=staff[1])
        return record_check(
            *access(by), key or uuid4(), DAY, SHIFT,
            CheckRequest(
                checked_at=now(), previous_revision=previous, recipe_id=recipe,
                staff=count, tasks=tasks,
            ),
        ).result.shift  # fmt: skip

    def close(task: UUID, by: Binding) -> object:
        return close_task(
            *access(by),
            uuid4(),
            task,
            CloseTaskRequest(closed_at=now(), outcome="done"),
        )

    # No roster is not an empty shift.
    seen = look()
    assert seen.bookings is None and "roster_missing" in seen.gaps
    content = (
        HEADER
        + "".join(
            f"S{n:02},{SHIFT_SITE},{DAY},{SHIFT},P{n},HD,PAYER\n" for n in range(18)
        )
        + f"LATE,{SHIFT_SITE},{DAY},PM,P1,HD,PAYER\n"
    ).encode()
    commit_roster(
        *access(nurse), uuid4(), content, sha256(content).hexdigest(), DAY, now()
    )
    fault = open_fault(
        *access(nurse), uuid4(), STATIONS[0],
        FaultRequest(
            observed_at=now(), station_id=STATIONS[0], reason="pump_alarm",
            owner_id=AVERY, due_at=DUE,
        ),
    ).result.fault_id  # fmt: skip

    # 18 bookings, 17 stations and 16 kits: one and two are missing, never three.
    seen = look()
    assert (seen.bookings, seen.revision) == (18, 0)
    assert (seen.stations.status, seen.stations.have, seen.stations.short) == (
        "short", 17, 1,
    )  # fmt: skip
    assert (seen.kits.status, seen.kits.have, seen.kits.short) == ("short", 16, 2)
    # Nobody counted the staff, and nobody took a reading.
    assert (seen.staff.status, seen.staff.have) == ("unknown", None)
    assert [(m.loop_id, m.kind) for m in seen.missing_readings] == [(LOOP, "tds")]
    assert [loop.readiness for loop in seen.loops] == ["released"]
    assert set(seen.gaps) == {
        "stations_short", "kits_short", "staff_unknown", "readings_missing",
    }  # fmt: skip
    # Without a recipe the kits are unknown, not absent.
    assert look(recipe=None).kits.status == "unknown"

    # Every gap needs an owner and a due time.
    first = (gap("stations_short"), gap("kits_short"), gap("readings_missing"))
    error = refused("owner_required", lambda: check(0, *first, staff=None))
    assert error.fields == ("staff_unknown",)
    refused("owner_required", lambda: check(0, staff=(6, 6)))
    assert refused("owner_required", lambda: check(0, *first, staff=(5, 6))).fields == (
        "staff_short",
    )
    refused(
        "unknown_owner", lambda: check(0, *first[1:], gap("stations_short", uuid4()))
    )
    past = now() - timedelta(minutes=1)
    refused(
        "due_in_past", lambda: check(0, *first[1:], gap("stations_short", due_at=past))
    )
    refused("not_a_gap", lambda: check(0, *first, gap("kits_unknown")))
    refused("stale_check", lambda: check(1, *first))
    refused("unknown_recipe", lambda: check(0, *first, recipe=uuid4()))
    assert look().revision == 0 and look().tasks == ()

    session = read_roster(*access(nurse), DAY).sessions[0].session_id
    follow_up = TaskRequest(
        kind="clinical", reason="missed_last_visit", subject_ref=session,
        owner_id=AVERY, due_at=DUE,
    )  # fmt: skip
    chore = TaskRequest(
        kind="action", reason="call_supplier", owner_id=AVERY, due_at=DUE
    )
    key = uuid4()
    request = (*first, follow_up, chore)
    saved = check(0, *request, key=key)
    assert saved.revision == 1 and len(saved.tasks) == 5
    assert saved.recipe_id == RECIPE == look(recipe=None).recipe_id
    assert (saved.staff.status, saved.staff.have, saved.staff.need) == ("ready", 6, 6)
    tasks = {t.reason: t for t in saved.tasks}

    # Only a new check clears a gap. Only the care team closes clinical work.
    refused("gap_open", lambda: close(tasks["kits_short"].task_id, manager))
    refused("clinical_only", lambda: close(tasks["missed_last_visit"].task_id, manager))
    refused("not_found", lambda: close(uuid4(), manager))
    refused("not_found", lambda: close(tasks["call_supplier"].task_id, abroad))
    refused("not_found", lambda: close(tasks["call_supplier"].task_id, entity))
    with denied():
        close(tasks["call_supplier"].task_id, billing)
    with denied():
        look(billing)

    # Restore the station, receive two kits and take the reading.
    return_asset(*access(nurse), uuid4(), fault, ReturnRequest(returned_at=now()))
    receive(runtime, TUBING, SPARE_LOT, "2", 2)
    # An old reading, or one that needs a review, is still a missing one.
    for unit, minutes in (("ppm", 40), ("mg/l", 0), ("ppm", 0)):
        assert "readings_missing" in look().gaps
        record_reading(
            *access(nurse), uuid4(),
            ReadingRequest(
                meter_id=METER, value="9", unit=unit,
                captured_at=now() - timedelta(minutes=minutes),
            ),
        )  # fmt: skip
    seen = look()
    assert (seen.stations.status, seen.kits.status, seen.gaps) == ("ready", "ready", ())
    assert len(seen.tasks) == 5, "a page view closes nothing"
    after = check(1)
    assert after.revision == 2
    assert {t.reason for t in after.tasks} == {"missed_last_visit", "call_supplier"}
    close(tasks["call_supplier"].task_id, manager)
    refused("already_closed", lambda: close(tasks["call_supplier"].task_id, manager))
    close(tasks["missed_last_visit"].task_id, nurse)
    assert look().tasks == ()

    # Kits set aside for this shift still count for it. Others do not.
    def set_aside(source: UUID, until: datetime = DUE, lot: UUID = SPARE_LOT) -> None:
        reserve(
            *access(nurse), uuid4(),
            ReserveRequest(
                reserved_at=now(), lot_id=lot, quantity="1", source_ref=source,
                expires_at=until,
            ),
        )  # fmt: skip

    # Everything is judged at one moment, however long the look takes.
    def linger(conn: Connection) -> set[UUID]:
        sleep(2)
        return faulty(conn)

    asked: list[datetime | None] = []

    def note(conn: Connection, at: datetime | None = None) -> dict[UUID, Any]:
        asked.append(at)
        return {}

    have = look().kits.have
    assert have is not None
    set_aside(uuid4(), now() + timedelta(seconds=1.5))
    with (
        patch("app.centre.handover.service.faulty", linger),
        patch.object(service, "blocks", note),
    ):
        seen = look()
    # Another shift's tube was free again before the end, so the look began again.
    assert (seen.kits.have, len(asked), seen.as_of) == (have, 2, asked[-1])
    # What the database judges by its own clock is looked at again if it changed.
    asked.clear()

    def over(conn: Connection, after: datetime) -> dict[UUID, datetime]:
        first = asked[0]
        assert first is not None
        return {LOOP: first + timedelta(microseconds=1)}

    with patch.object(service, "blocks", note), patch.object(service, "ends", over):
        assert look().as_of == asked[-1]
    assert len(asked) == 2
    # A contact that ended before hides no reading that ends now.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            """INSERT INTO writer_contact (operator_id,site_id,loop_id,device_id)
               VALUES (%s,%s,%s,%s)""",
            (*OWNER, LOOP, uuid4()),
        )
        # With something still to send, a contact ends at once.
        conn.exec_driver_sql(
            "UPDATE writer_contact SET sequence=1, pending=1 WHERE loop_id=%s", (LOOP,)
        )
        reading: datetime = conn.exec_driver_sql(
            """SELECT max(captured_at) + interval '30 minutes' FROM asset_reading
               WHERE meter_id = %s""",
            (METER,),
        ).scalar_one()
    with scoped_transaction(runtime, HERE) as conn:
        assert ends(conn)[LOOP] < now() and ends(conn, now()) == {LOOP: reading}
    with admin.begin() as conn:
        conn.exec_driver_sql("DELETE FROM writer_contact WHERE loop_id = %s", (LOOP,))
    # The same for a release of the water that ends.
    asked.clear()
    until = """UPDATE centre_loop SET release_until = %s, version = version + 1,
        confirmed_version = version + 1 WHERE loop_id = %s"""
    with admin.begin() as conn:
        conn.exec_driver_sql(until, (now() + timedelta(seconds=1.5), LOOP))
    with (
        patch("app.centre.handover.service.faulty", linger),
        patch.object(service, "blocks", note),
    ):
        assert [one.readiness for one in look().loops] == ["stale"]
    assert len(asked) == 2
    with admin.begin() as conn:
        conn.exec_driver_sql(until, (now() + timedelta(hours=1), LOOP))
    # The moment is never later than what the look could see.
    with scoped_transaction(runtime, HERE, one_moment=True) as conn:
        begun = conn.scalar(text("SELECT transaction_timestamp()"))
        sleep(0.1)
        once = service._look(conn, DAY, SHIFT, RECIPE, None, fresh=False)
        assert once is not None and once.as_of == begun
    assert look().kits.have == have
    set_aside(session)
    assert look().kits.have == 18
    # One that ends while the stock is counted was never in the way of its own shift.
    ended = text(str(service._STOCK).replace(":now", "'infinity'"))
    with patch.object(service, "_STOCK", ended):
        assert look().kits.have == 18
    set_aside(uuid4())
    assert (look().kits.have, look().kits.short) == (17, 1)
    # Only people who work here can own a task.
    refused("unknown_owner", lambda: check(2, gap("kits_short", BLAIR)))
    with admin.begin() as conn:
        conn.exec_driver_sql(
            """INSERT INTO assignment VALUES (%s,%s,%s,%s,NULL,'capture','v1',
                now()-interval '1 hour',now()+interval '1 day')""",
            (OWNER[0], UUID(int=90_990), BLAIR, OWNER[1]),
        )
    # Its time can also run out while the check waits for another one.
    slow = rules.kits

    def wait(*given: Any) -> Any:
        sleep(2)
        return slow(*given)

    with patch.object(rules, "kits", wait):
        soon = gap("kits_short", due_at=now() + timedelta(seconds=1.5))
        refused("due_in_past", lambda: check(2, soon))
    # Everybody who looks after a gap works here at the same time.
    questions: list[str] = []

    def count(conn: Any, cursor: Any, sql: str, *rest: Any) -> None:
        questions.extend([sql] if "works_here" in sql else [])

    listen(runtime, "before_cursor_execute", count)
    refused("unknown_owner", lambda: check(2, gap("kits_short", uuid4()), chore))
    remove(runtime, "before_cursor_execute", count)
    assert len(questions) == 1
    # A gap that stays keeps its task. A new one for the same gap replaces it.
    third = check(2, gap("kits_short"))
    (kept,) = third.tasks
    assert check(3).tasks == (kept,)
    (moved,) = check(4, gap("kits_short", BLAIR)).tasks
    assert (moved.owner_id, moved.task_id == kept.task_id) == (BLAIR, False)

    # Somebody who no longer works here does not look after a gap.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE assignment SET revoked_at=now() WHERE id=%s", (UUID(int=90_990),)
        )
    error = refused("owner_required", lambda: check(5))
    assert error.fields == ("kits_short",)
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE assignment SET revoked_at=NULL WHERE id=%s", (UUID(int=90_990),)
        )

    # What arrives and what fails during a look never mix into a state that was not.
    def change(conn: Connection) -> set[UUID]:
        out = faulty(conn)
        with ThreadPoolExecutor(1) as other:
            other.submit(receive, runtime, TUBING, UUID(int=90_031), "1", 3).result(20)
        return out

    with patch("app.centre.handover.service.faulty", change):
        assert look().kits.have == 17
    assert look().kits.have == 18

    # A lot that expires before the shift is known to be of no use to it.
    far = date(2098, 9, 7)
    content = f"{HEADER}FAR,{SHIFT_SITE},{far},{SHIFT},P1,HD,PAYER\n".encode()
    commit_roster(
        *access(nurse), uuid4(), content, sha256(content).hexdigest(), far, now()
    )
    receive(runtime, OLD_ITEM, UUID(int=90_032), "50", 4, far - timedelta(days=1))
    Catalogue(runtime).add_recipe(
        HERE, OLD_RECIPE, "SHIFT-KIT-OLD", 1, [(UUID(int=90_053), OLD_ITEM, "1")]
    )
    seen = read_shift(*access(manager), far, SHIFT, OLD_RECIPE)
    assert (seen.kits.status, seen.kits.have, seen.kits.short) == ("short", 0, 1)
    # So nobody has to count it first.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            """INSERT INTO stock_lot (operator_id,site_id,entity_key,id,item_id,lot_code,
                   expiry,actor_id) VALUES (%s,%s,'site',%s,%s,'NEVER-COUNTED',%s,%s)""",
            (*OWNER, uuid4(), OLD_ITEM, far - timedelta(days=1), AVERY),
        )
    assert read_shift(*access(manager), far, SHIFT, OLD_RECIPE).kits == seen.kits

    # An open hold blocks. It is not the same as unknown.
    record_reading(
        *access(nurse), uuid4(),
        ReadingRequest(meter_id=METER, value="80", unit="ppm", captured_at=now()),
    )  # fmt: skip
    seen = look()
    assert [loop.readiness for loop in seen.loops] == ["held"]
    assert "release_blocked" in seen.gaps and "release_unknown" not in seen.gaps
    refused("owner_required", lambda: check(5))

    # Two managers save the same revision. One has to look again.
    both_tasks = (gap("release_blocked"), chore)
    with ThreadPoolExecutor(2) as pool:
        tries = [pool.submit(check, 5, *both_tasks) for _ in range(2)]
    errors = [t.exception() for t in tries]
    assert errors.count(None) == 1
    assert [e.code for e in errors if isinstance(e, Refused)] == ["stale_check"]

    # A kit with a newer revision is shown as such, and no new check uses it.
    given = CheckRequest(
        checked_at=now(), previous_revision=6, recipe_id=RECIPE,
        staff=StaffCount(present=6, needed=6),
    )  # fmt: skip
    again = uuid4()
    record_check(*access(manager), again, DAY, SHIFT, given)
    assert look().newer_recipe_id is None
    newer = uuid4()

    def publish(conn: Connection) -> Any:
        """The newer revision arrives after the figures of a check were read."""
        out = faulty(conn)
        if look_first and look_first.pop():
            with ThreadPoolExecutor(1) as other:
                lines = [(uuid4(), TUBING, "2"), (uuid4(), SALINE, "0.5")]
                other.submit(
                    Catalogue(runtime).add_recipe, HERE, newer, "SHIFT-KIT", 2, lines
                ).result(20)
        return out

    look_first = [True]
    with patch("app.centre.handover.service.faulty", publish):
        refused("recipe_superseded", lambda: check(7))
    assert look().revision == 7
    assert look().newer_recipe_id == look(recipe=None).newer_recipe_id == newer
    assert refused("recipe_superseded", lambda: check(7)).fields == ("recipe_id",)
    # A repeat of what was saved before still gets its answer.
    record_check(*access(manager), again, DAY, SHIFT, given)
    assert look(recipe=newer).newer_recipe_id is None
    # Whoever reads the shift sees what the newer kit needs, also before the change.
    assert look().kits == look(recipe=newer).kits and look().kits.have == 9
    assert "kits_short" in look(recipe=None).gaps

    # What changes while a check waits for another one is in the check that is saved.
    def take(conn: Connection) -> set[UUID]:
        out = faulty(conn)
        while waiting:
            waiting.pop()()
        return out

    waiting: list[Callable[[], None]] = [
        lambda: set_aside(uuid4(), lot=LOTS[TUBING])
    ] * 2
    with patch("app.centre.handover.service.faulty", take):
        assert check(7, gap("kits_short"), recipe=newer).recipe_id == newer
    with admin.connect() as conn:
        counts = conn.exec_driver_sql(
            """SELECT kits FROM shift_check WHERE recipe_id = %s""", (newer,)
        ).all()
    assert [row.kits for row in counts] == [8]

    # Another shift, scope and operator are separate.
    other = read_shift(*access(manager), DAY, "PM", RECIPE)
    assert (other.bookings, other.revision, other.tasks) == (1, 0, ())
    for by in (abroad, entity):
        assert read_shift(*access(by), DAY, SHIFT, None).tasks == ()

    # The database keeps the rules without the service.
    latest = """SELECT operator_id,site_id,entity_id,%s,service_date,shift_code,
        revision+1,cutoff,recipe_id,bookings,stations,kits,staff_present,staff_needed,
        loops,ARRAY['staff_short'],actor_id FROM shift_check ORDER BY revision DESC LIMIT 1"""
    with admin.connect() as conn:
        event: UUID = conn.exec_driver_sql(
            """SELECT event_id FROM observation o WHERE event_type = 'reading.recorded'
               AND operator_id = %s AND site_id = %s LIMIT 1""",
            OWNER,
        ).scalar_one()
    with denied("23514"), scoped_transaction(runtime, HERE) as conn:
        conn.exec_driver_sql(
            """INSERT INTO shift_check (operator_id,site_id,entity_id,id,service_date,
               shift_code,revision,cutoff,recipe_id,bookings,stations,kits,staff_present,
               staff_needed,loops,gaps,actor_id) """
            + latest,
            (event,),
        )
    for sql, code in (
        ("UPDATE handover_task SET due_at=now()", "42501"),
        ("DELETE FROM handover_task", "42501"),
        ("UPDATE shift_check SET gaps='{}'", "42501"),
    ):
        with denied(code), scoped_transaction(runtime, HERE) as conn:
            conn.exec_driver_sql(sql)
    for sql, code in (
        (
            "UPDATE handover_task SET outcome='x' WHERE closed_event_id IS NOT NULL",
            "23514",
        ),
        ("UPDATE handover_task SET due_at=now()", "23514"),
        (
            "UPDATE handover_task SET closed_event_id=check_id, outcome='x', due_at=now()"
            " WHERE closed_event_id IS NULL AND kind = 'action'",
            "23514",
        ),
        ("DELETE FROM handover_task", "23514"),
        ("DELETE FROM shift_check", "55000"),
    ):
        with denied(code), admin.begin() as conn:
            conn.exec_driver_sql(sql)
    print("Verified shift readiness, owned gaps and handover on PostgreSQL.")
