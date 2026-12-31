"""Exercise frozen weekly metric runs under real grants and row security.

Runs after the billing comparison proof on the same disposable database.
"""

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from functools import partial
from hashlib import sha256
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, event, text

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import scoped_transaction
from app.patients.keys import PatientKeys
from app.reporting.metrics.contracts import MetricRun, RunRequest
from app.reporting.metrics.rules import METRICS, monday
from app.reporting.metrics.service import (
    _FACTS,
    Computed,
    read_run,
    read_sessions,
    read_week,
    run_week,
)
from app.sessions.lifecycle import Refused
from app.sessions.service import commit_roster
from tools.ci.services.identity import (
    COVER,
    PRIMARY,
    SECOND,
    SITE,
    SITE_ONLY,
    denied,
)

HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
TABLES = (
    "metric_run",
    "metric_member",
    "metric_value",
    "stock_movement",
    "observation",
    "command_receipt",
    "event_outbox",
)


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def independent(admin: Engine, start: date) -> dict[str, tuple[int, int]]:
    """Recount from the raw tables without the service or its rules."""
    with admin.connect() as conn:
        row: Any = conn.execute(
            text("""
                SELECT count(*), count(*) FILTER (WHERE used > 0 AND used = scanned),
                       count(*) FILTER (WHERE used = 0)
                FROM (SELECT s.id, count(u.id) AS used,
                             count(u.id) FILTER (WHERE u.capture = 'barcode') AS scanned
                      FROM care_session s
                      JOIN site w ON w.operator_id = s.operator_id AND w.id = s.site_id
                      JOIN session_event e ON e.operator_id = s.operator_id
                           AND e.session_id = s.id AND e.kind = 'started'
                      LEFT JOIN serial_use u ON u.operator_id = s.operator_id
                           AND u.session_id = s.id
                      WHERE s.state IN ('completed', 'shortened')
                        AND s.operator_id = :operator AND s.site_id = :site
                        AND s.entity_id = :entity
                        AND date_trunc('week', e.observed_at AT TIME ZONE w.timezone)
                            = CAST(:start AS timestamp)
                      GROUP BY s.id) x"""),
            dict(
                operator=PRIMARY.operator_id,
                site=SITE,
                entity=PRIMARY.entity_id,
                start=start,
            ),
        ).one()
    total, scanned, missing = row
    return {
        "verified_coverage": (scanned, total),
        "unverified_capture": (total - scanned - missing, total),
        "no_recorded_use": (missing, total),
    }


def verify(admin: Engine, runtime: Engine) -> None:
    with admin.begin() as conn:
        conn.exec_driver_sql(
            """GRANT SELECT, INSERT ON public.metric_run, public.metric_member,
               public.metric_value TO scope_reader"""
        )
    nurse = Binding(subject=str(PRIMARY.principal_id), role="capture", scope=PRIMARY)
    manager = Binding(subject=str(COVER.principal_id), role="manager", scope=COVER)
    foreign = Binding(subject=str(SECOND.principal_id), role="manager", scope=SECOND)
    site_only = Binding(
        subject=str(SITE_ONLY.principal_id), role="manager", scope=SITE_ONLY
    )
    access = Access(
        runtime,
        "demo",
        (nurse, manager, foreign, site_only),
        FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )
    ask = (access, manager.subject, manager)
    counter = iter(range(72_000, 79_000))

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

    def compute(
        start: date, command: UUID | None = None, at: datetime | None = None
    ) -> Computed:
        body = RunRequest(occurred_at=at or now(), week_start=start)
        return run_week(*ask, command or key(), body)

    def shown(run: MetricRun) -> dict[str, Any]:
        return {v.metric: (v.numerator, v.denominator) for v in run.values}

    with admin.connect() as conn:
        today: date = conn.execute(
            text(
                "SELECT timezone(timezone, now())::date FROM site"
                " WHERE operator_id=:o AND id=:s"
            ),
            {"o": PRIMARY.operator_id, "s": SITE},
        ).scalar_one()
    week = monday(today)

    # Totals agree with a separate count, and earlier proofs left every kind.
    refused("not_computed", lambda: read_week(*ask, week))
    before = counts()
    first, at = key(), now()
    done = compute(week, first, at)
    run = done.result.run
    assert done.created and run.run_id == first
    expected = independent(admin, week)
    assert shown(run) == expected
    total = expected["verified_coverage"][1]
    assert expected["verified_coverage"][0] > 0
    assert sum(n for n, _ in expected.values()) == total
    assert not run.week_complete and run.week_end == week + timedelta(days=6)
    assert run.sources.roster and run.sources.sessions and run.sources.uses
    assert run.cutoff >= run.sources.uses
    after = counts()
    assert {t: after[t] - before[t] for t in TABLES if after[t] != before[t]} == {
        "metric_run": 1,
        "metric_member": 3 * total,
        "metric_value": 3,
        "observation": 1,
        "command_receipt": 1,
        "event_outbox": 1,
    }
    replay = compute(week, first, at)
    assert not replay.created and replay.result == done.result
    assert counts() == after
    refused("command_conflict", lambda: compute(week - timedelta(days=7), first, at))
    refused("week_not_started", lambda: compute(week + timedelta(days=7)))
    refused("time_in_future", lambda: compute(week, at=now() + timedelta(hours=1)))
    assert counts() == after

    # The drill-down holds exactly the counted sessions, page by page.
    for metric in METRICS:
        ids: list[UUID] = []
        cursor = None
        while True:
            page = read_sessions(*ask, first, metric, True, cursor, 2)
            ids += [s.session_id for s in page.sessions]
            cursor = page.next_cursor
            if cursor is None:
                break
        everything = read_sessions(*ask, first, metric).sessions
        assert len(ids) == len(set(ids)) == expected[metric][0]
        assert len(everything) == total
        assert {s.session_id for s in everything if s.counted} == set(ids)

    # A new fact changes a new run and never the frozen one.
    older = week - timedelta(days=700)
    empty = compute(older).result.run
    assert {(v.numerator, v.unknown_reason) for v in empty.values} == {
        (None, "no_roster")
    }
    assert empty.week_complete and empty.unresolved_sessions == 0
    content = (HEADER + f"M-1,{SITE},{older},AM,P-M1,HD,PAYER\n").encode()
    commit_roster(
        access, nurse.subject, nurse, key(), content,
        sha256(content).hexdigest(), today, now(),
    )  # fmt: skip
    booked = compute(older).result.run
    assert {(v.denominator, v.unknown_reason) for v in booked.values} == {
        (0, "no_eligible_sessions")
    }
    assert booked.unresolved_sessions == 1
    assert read_run(*ask, empty.run_id) == empty
    assert read_week(*ask, older) == booked

    two_serials(admin, week, total)
    moved_week(admin, compute, week, shown, expected)

    # Any failed write leaves nothing behind.
    for table in ("metric_run", "metric_member", "metric_value", "event_outbox"):
        steady, failed = counts(), False

        def inject(
            conn: Any, cursor: Any, statement: str, *rest: Any, table: str = table
        ) -> None:
            nonlocal failed
            if statement.lstrip().startswith(f"INSERT INTO public.{table}"):
                failed = True
                raise RuntimeError("Injected after database write")

        event.listen(runtime, "after_cursor_execute", inject)
        try:
            compute(week)
        except RuntimeError as error:
            assert str(error) == "Injected after database write"
        finally:
            event.remove(runtime, "after_cursor_execute", inject)
        assert failed and counts() == steady, table

    # Roles, entities and operators stay apart.
    for call in (
        lambda: read_week(access, nurse.subject, nurse, week),
        lambda: run_week(
            access, nurse.subject, nurse, key(),
            RunRequest(occurred_at=now(), week_start=week),
        ),
    ):  # fmt: skip
        with denied():
            call()
    for other in (foreign, site_only):
        there = (access, other.subject, other)
        refused("not_found", partial(read_run, *there, first))
        refused("not_found", partial(read_sessions, *there, first, METRICS[0]))
        mine = run_week(
            access, other.subject, other, key(),
            RunRequest(occurred_at=now(), week_start=older),
        ).result.run  # fmt: skip
        assert mine.unresolved_sessions == 0
        assert {v.unknown_reason for v in mine.values} == {"no_roster"}

    # Two managers may run the same week at once. Each gets a whole run.
    with ThreadPoolExecutor(2) as pool:
        pair = [r.result.run for r in pool.map(compute, (week, week), timeout=20)]
    assert pair[0].cutoff != pair[1].cutoff and shown(pair[0]) == shown(pair[1])

    database_rules(runtime, first, total)
    print("Verified weekly metric runs, unknowns, freezing, roles and isolation.")


def two_serials(admin: Engine, week: date, total: int) -> None:
    """The store allows one serial for each session today. The query and rule
    must still refuse a replacement that was only partly scanned."""
    with admin.connect() as conn:
        name: str = conn.exec_driver_sql(
            """SELECT conname FROM pg_constraint WHERE conrelid='serial_use'::regclass
               AND contype='u' AND pg_get_constraintdef(oid) LIKE '%%entity_key, session_id)'"""
        ).scalar_one()
        conn.exec_driver_sql(f'ALTER TABLE serial_use DROP CONSTRAINT "{name}"')
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        chosen: UUID = conn.exec_driver_sql(
            """INSERT INTO serial_use (operator_id, site_id, entity_id, session_id, serial_id,
                   use_no, patient_ref, capture, verification_kind, verified_by, event_id, actor_id)
               SELECT u.operator_id, u.site_id, u.entity_id, u.session_id, u.serial_id, 99,
                   u.patient_ref, 'manual', u.verification_kind, u.verified_by,
                   gen_random_uuid(), u.actor_id
               FROM serial_use u JOIN care_session s ON s.id = u.session_id
               JOIN session_event e ON e.session_id = s.id AND e.kind = 'started'
               WHERE u.capture = 'barcode' AND s.state = 'completed' AND u.operator_id = %s
                 AND e.observed_at >= %s LIMIT 1 RETURNING session_id""",
            (PRIMARY.operator_id, datetime.now(UTC) - timedelta(minutes=10)),
        ).scalar_one()
        rows = conn.execute(
            _FACTS, {"first": week, "last": week + timedelta(days=6)}
        ).first()
        assert rows is not None
        found = {row["id"]: row["captures"] for row in rows.sessions}
        assert found[str(chosen)] == ["barcode", "manual"]
        assert json.dumps(rows.sources) and total
        conn.rollback()


def moved_week(
    admin: Engine,
    compute: Callable[[date], Computed],
    week: date,
    shown: Callable[[MetricRun], dict[str, Any]],
    expected: dict[str, tuple[int, int]],
) -> None:
    """Care counts in the week it started, not the week it was booked for."""
    with admin.connect() as conn:
        booked_elsewhere: int = conn.execute(
            text("""
                SELECT count(*) FROM care_session s
                JOIN session_event e ON e.session_id = s.id AND e.kind = 'started'
                JOIN import_row r ON r.batch_id = s.batch_id AND r.line = s.line
                WHERE s.operator_id = :operator AND s.entity_id = :entity
                  AND s.state IN ('completed', 'shortened')
                  AND (r.payload->>'service_date')::date
                      < date_trunc('week', e.observed_at)::date"""),
            dict(operator=PRIMARY.operator_id, entity=PRIMARY.entity_id),
        ).scalar_one()
    assert booked_elsewhere > 0
    assert shown(compute(week).result.run) == expected


def database_rules(runtime: Engine, run: UUID, total: int) -> None:
    """The database refuses what the service would never send."""
    base = dict(
        operator=COVER.operator_id, site=SITE, entity=COVER.entity_id,
        actor=COVER.principal_id, run=run, stranger=UUID(int=1),
    )  # fmt: skip
    with scoped_transaction(runtime, COVER) as conn:
        base["session"] = conn.execute(
            text("SELECT session_id FROM metric_member WHERE run_id = :run LIMIT 1"),
            {"run": run},
        ).scalar_one()
        base["draft"] = conn.execute(
            text("SELECT id FROM care_session WHERE state = 'draft' LIMIT 1")
        ).scalar_one()
    member = """INSERT INTO metric_member (operator_id, site_id, entity_id, run_id,
        metric_code, session_id, counted, captures, actor_id)
        VALUES (:operator, :site, :entity, :run, '{code}', {session}, true, '{{barcode}}', {actor})"""
    value = """INSERT INTO metric_value (operator_id, site_id, entity_id, run_id, metric_code,
        numerator, denominator, unknown_reason, actor_id)
        VALUES (:operator, :site, :entity, :run, 'extra', {numbers}, :actor)"""
    extra = member.format(code="extra", session=":session", actor=":actor")
    attempts = [
        ("23514", [member.format(code="verified_coverage", session=":session", actor=":actor")]),
        ("23514", [member.format(code="extra", session=":draft", actor=":actor")]),
        ("42501", [member.format(code="extra", session=":session", actor=":stranger")]),
        ("23514", [extra, value.format(numbers="1, 2, NULL")]),
        ("23514", [extra, value.format(numbers="0, 1, NULL")]),
        ("23514", [value.format(numbers="0, 0, NULL")]),
        ("23514", [value.format(numbers="0, 0, 'no_roster'")]),
        ("23514", [value.format(numbers="NULL, NULL, 'no_eligible_sessions'")]),
        ("42501", ["UPDATE metric_value SET numerator = 0"]),
        ("42501", ["DELETE FROM metric_run"]),
    ]  # fmt: skip
    for code, statements in attempts:
        with denied(code), scoped_transaction(runtime, COVER) as conn:
            for statement in statements:
                conn.execute(text(statement), base)
    with scoped_transaction(runtime, COVER) as conn:
        conn.execute(text(extra), base)
        conn.execute(text(value.format(numbers="1, 1, NULL")), base)
        conn.rollback()
