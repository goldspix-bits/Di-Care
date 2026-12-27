"""Work every figure of a digest out again from the raw rows, and pool centres."""

import json
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.identity.access import Access, Binding, FixedRoles, PolicyUnavailable
from app.identity.scope import Scope
from app.patients.keys import PatientKeys
from app.reporting.digest.contracts import Digest, RevisionRequest, Rollup
from app.reporting.digest.service import (
    list_digests,
    read_digest,
    read_rollup,
    revise_digest,
    run_monday,
)
from app.sessions.lifecycle import Refused
from app.sessions.service import commit_roster, read_roster
from tools.ci.services.identity import PRIMARY, REGION, SECOND

OPERATOR = PRIMARY.operator_id
EVE, FAY = UUID(int=170_050), UUID(int=170_051)
# Two centres with unequal weeks, one that never got a digest, and one of others.
BIG, SMALL, LATE, OTHER = (UUID(int=170_900 + n) for n in range(4))
PLACES = (BIG, SMALL, LATE, OTHER)
HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
# For each centre: how the serial of each delivered session was captured, if any.
WEEKS: dict[UUID, list[list[str]]] = {
    BIG: [["barcode"]] * 5 + [["manual"], ["manual"], []],
    SMALL: [["barcode"]],
    OTHER: [["manual"]] * 3,
}


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def deliver(
    admin: Engine, scope: Scope, sessions: list[UUID], day: date, used: list[list[str]]
) -> None:
    """Sessions of last week. Nobody can start a session in the past, so the rows
    are written past the rules, but complete."""
    owner = (scope.operator_id, scope.site_id)
    at = datetime(day.year, day.month, day.day, 9, tzinfo=UTC)
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("SET LOCAL session_replication_role = replica")

        def observe(kind: str) -> UUID:
            event = uuid4()
            run(
                """INSERT INTO observation (operator_id,site_id,event_id,actor_id,
                   event_type,schema_version,correlation_id,occurred_at,
                   business_date,site_timezone,payload)
                   VALUES (%s,%s,%s,%s,%s,1,%s,%s,%s,'UTC','{}')""",
                (*owner, event, scope.principal_id, kind, event, at, day),
            )
            return event

        for session, captures in zip(sessions, used, strict=True):
            for ordinal, kind in ((2, "started"), (3, "completed")):
                run(
                    """INSERT INTO session_event (operator_id,site_id,session_id,ordinal,
                       kind,event_id,observed_at,actor_id)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (*owner, session, ordinal, kind, observe("session." + kind), at,
                     scope.principal_id),
                )  # fmt: skip
            run(
                "UPDATE care_session SET state='completed', station_id=%s, loop_version=1"
                " WHERE id=%s",
                (scope.site_id, session),
            )
            for capture in captures:
                serial = uuid4()
                run(
                    """INSERT INTO serial_unit (operator_id,site_id,id,owner,serial,
                       patient_ref,provenance_ref,issued_location,max_uses,actor_id)
                       SELECT operator_id,site_id,%s,'BYO',%s,patient_ref,'form','x',9,
                              actor_id FROM care_session WHERE id=%s""",
                    (serial, f"RC{serial.hex[:12].upper()}", session),
                )
                run(
                    """INSERT INTO serial_use (operator_id,site_id,session_id,serial_id,
                       use_no,patient_ref,capture,verification_kind,verified_by,event_id,
                       actor_id)
                       SELECT operator_id,site_id,id,%s,1,patient_ref,%s,'byo_visual',
                              actor_id,%s,actor_id FROM care_session WHERE id=%s""",
                    (serial, capture, observe("serial.used"), session),
                )


def seed(admin: Engine) -> dict[tuple[UUID, UUID], Scope]:
    scopes = {}
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        for person in (EVE, FAY):
            run(
                "INSERT INTO principal (operator_id,id,issuer,subject)"
                " VALUES (%s,%s,'demo',%s)",
                (OPERATOR, person, str(person)),
            )
        for n, place in enumerate(PLACES):
            run(
                "INSERT INTO site VALUES (%s,%s,%s,%s,'UTC')",
                (OPERATOR, place, REGION, str(place)),
            )
            run(
                """INSERT INTO centre_loop (operator_id,site_id,loop_id,version,status,
                   policy_id,released_at,release_until,confirmed_version,confirmed_at,
                   confirmed_until) VALUES (%s,%s,%s,1,'released',%s,now(),
                   now()+interval '1 hour',1,now(),now()+interval '1 hour')""",
                (OPERATOR, place, place, uuid4()),
            )
            run(
                """INSERT INTO centre_station (operator_id,site_id,station_id,loop_id)
                   VALUES (%s,%s,%s,%s)""",
                (OPERATOR, place, place, place),
            )
            # Eve manages the first three. Fay manages the last, and shares the first.
            for person in (EVE,) if place in (SMALL, LATE) else (EVE, FAY):
                if (person, place) == (EVE, OTHER):
                    continue
                grant = UUID(int=170_100 + 10 * n + (person == FAY))
                scopes[person, place] = Scope(OPERATOR, person, place, None, grant)
                run(
                    """INSERT INTO assignment VALUES (%s,%s,%s,%s,NULL,'manager','v1',
                        now()-interval '1 hour',now()+interval '1 day')""",
                    (OPERATOR, grant, person, place),
                )
            grant = UUID(int=170_200 + n)
            scopes[PRIMARY.principal_id, place] = Scope(
                OPERATOR, PRIMARY.principal_id, place, None, grant
            )
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,NULL,'capture','v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (OPERATOR, grant, PRIMARY.principal_id, place),
            )
        # The same login also manages a centre of another operator.
        run(
            "INSERT INTO principal (operator_id,id,issuer,subject)"
            " VALUES (%s,%s,'demo',%s)",
            (SECOND.operator_id, EVE, str(EVE)),
        )
        abroad = Scope(
            SECOND.operator_id, EVE, SECOND.site_id, SECOND.entity_id, UUID(int=170_300)
        )
        scopes[EVE, SECOND.site_id] = abroad
        run(
            """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,'manager','v1',
                now()-interval '1 hour',now()+interval '1 day')""",
            (abroad.operator_id, abroad.assignment_id, EVE, abroad.site_id,
             abroad.entity_id),
        )  # fmt: skip
    return scopes


# Written without what they refer to, so the end of this proof removes them again.
LOOSE: list[tuple[str, UUID]] = []


def tidy(admin: Engine) -> None:
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        for table, row in LOOSE:
            name = "link_id" if table == "follow_up" else "id"
            conn.exec_driver_sql(f"DELETE FROM {table} WHERE {name} = %s", (row,))


def waiting_work(admin: Engine, scope: Scope) -> None:
    """Something of every kind that a digest counts, and something it must not count."""
    base = dict(
        operator=scope.operator_id, site=scope.site_id, actor=scope.principal_id
    )
    now = datetime.now(UTC)
    hour = timedelta(hours=1)
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")

        def plain(table: str, **values: object) -> None:
            row = {"operator_id": base["operator"], "site_id": base["site"], **values}
            names, marks = ", ".join(row), ", ".join(f"%({n})s" for n in row)
            conn.exec_driver_sql(f"INSERT INTO {table} ({names}) VALUES ({marks})", row)

        def add(table: str, **values: object) -> None:
            plain(table, actor_id=base["actor"], **values)
            row = values["link_id" if table == "follow_up" else "id"]
            assert isinstance(row, UUID)
            LOOSE.append((table, row))

        def count(lot: UUID, at: datetime, off: int, cost: int | None, unit: str,
                  due: datetime) -> None:  # fmt: skip
            head, line = uuid4(), uuid4()
            add("count_snapshot", id=head, event_id=uuid4(), cutoff=at,
                business_date=at.date(), source_version="0" * 64)  # fmt: skip
            add("count_line", id=line, snapshot_id=head, line=1, item_id=lot,
                lot_id=lot, expected=10, observed=10 + off, unit_cost_minor=cost,
                currency=unit if cost else None)  # fmt: skip
            add("variance_case", id=uuid4(), line_id=line, item_id=lot,
                business_date=at.date(), delta=off, owner=base["actor"],
                due_at=due)  # fmt: skip

        twice, dollars, unknown = uuid4(), uuid4(), uuid4()
        for lot in (twice, dollars, unknown):
            code = f"RC-{lot.hex[:8].upper()}"
            add("stock_item", id=lot, code=code, base_unit="each")
            add("stock_lot", entity_key="site", id=lot, item_id=lot, lot_code=code)
        count(twice, now - 2 * hour, -9, 700, "INR", now + hour)
        count(twice, now - hour, -2, 700, "INR", now - hour)
        count(dollars, now - hour, 3, 100, "USD", now + hour)
        count(unknown, now - hour, 1, None, "", now + hour)
        for n in range(2):
            add("expense", id=uuid4(), source_ref=f"RC-{n}", revision=1,
                category="maintenance", amount_minor=5, currency="INR",
                evidence_ref="bill", state=("open", "approved")[n])  # fmt: skip
        add("adjustment", id=uuid4(), case_id=uuid4(), revision=1, lot_id=twice,
            delta=-2, cause="waste", evidence_ref="note")  # fmt: skip
        for n, due in enumerate((now - hour, now + hour, now - hour)):
            add("handover_task", id=uuid4(), check_id=uuid4(), service_date=now.date(),
                shift_code="AM", kind="gap", reason=("late", "gone", "done")[n], owner_id=base["actor"],
                due_at=due, closed_event_id=uuid4() if n == 2 else None,
                outcome="solved" if n == 2 else None)  # fmt: skip
        done, late = uuid4(), uuid4()
        for link, revision, state in (
            (done, 1, "open"), (done, 2, "done"), (late, 1, "open"),
        ):  # fmt: skip
            add("follow_up", link_id=link, revision=revision, event_id=uuid4(),
                owner_id=base["actor"], due_at=now - hour, action="call",
                state=state, reason="solved" if state == "done" else None)  # fmt: skip
        for released in (None, uuid4()):
            add("loop_hold", id=uuid4(), loop_id=uuid4(), policy_version="v",
                release_event_id=released)  # fmt: skip


def recompute(admin: Engine, digest: Digest, place: UUID) -> None:
    """Without the service, its rules or its stored results."""
    week, content = digest.week_start, digest.content
    run_ = content.summary.run
    made = content.queue.as_of
    where = {
        "operator": OPERATOR,
        "site_id": place,
        "week": week,
        "cutoff": run_.cutoff,
        "made": made,
        "saved": digest.created_at,
        "digest": digest.digest_id,
    }
    with admin.connect() as conn:

        def ask(sql: str) -> Any:
            return conn.exec_driver_sql(sql, where)

        delivered = ask("""
            SELECT s.id, array_remove(array_agg(u.capture), NULL) AS captures
            FROM care_session s
            JOIN session_event e ON e.session_id = s.id AND e.kind = 'started'
            LEFT JOIN serial_use u ON u.session_id = s.id
                 AND u.created_at <= %(cutoff)s
            WHERE s.site_id = %(site_id)s AND s.state IN ('completed', 'shortened')
              AND e.created_at <= %(cutoff)s
              AND (e.observed_at AT TIME ZONE 'UTC')::date
                  BETWEEN %(week)s AND %(week)s + 6
            GROUP BY s.id""").all()
        last = ask("""
            SELECT (SELECT max(received_at) FROM import_batch WHERE site_id=%(site_id)s
                    AND received_at <= %(cutoff)s),
                   (SELECT max(created_at) FROM session_event
                    WHERE site_id=%(site_id)s AND kind <> 'drafted'
                    AND created_at <= %(cutoff)s),
                   (SELECT max(created_at) FROM serial_use WHERE site_id=%(site_id)s
                    AND created_at <= %(cutoff)s),
                   (SELECT max(received_at) FROM asset_reading WHERE site_id=%(site_id)s
                    AND received_at <= %(made)s),
                   (SELECT max(created_at) FROM comparison_case
                    WHERE site_id=%(site_id)s AND created_at <= %(made)s)""").one()
        # Every open difference of the last count of a lot, by currency.
        cases = ask("""
            WITH last AS (
                SELECT DISTINCT ON (l.lot_id) l.*, s.cutoff AS counted FROM count_line l
                JOIN count_snapshot s ON s.id = l.snapshot_id
                WHERE l.site_id = %(site_id)s AND l.created_at <= %(cutoff)s
                ORDER BY l.lot_id, s.cutoff DESC, l.created_at DESC)
            SELECT c.due_at < %(cutoff)s AS late, l.currency,
                   (l.counted AT TIME ZONE 'UTC')::date
                       BETWEEN %(week)s AND %(week)s + 6 AS fresh,
                   abs(l.observed - l.expected) * l.unit_cost_minor AS cost
            FROM variance_case c JOIN last l ON l.id = c.line_id""").all()
        bills = ask("""
            SELECT state, count(*) FROM (
                SELECT DISTINCT ON (session_id) state FROM comparison_case
                WHERE site_id = %(site_id)s AND created_at <= %(cutoff)s
                ORDER BY session_id, revision DESC) last GROUP BY 1""").all()
        waiting = ask("""
            WITH task AS (SELECT due_at < %(made)s AS late FROM handover_task
                    WHERE site_id = %(site_id)s AND created_at <= %(made)s
                      AND closed_event_id IS NULL),
                follow AS (SELECT due_at < %(made)s AS late FROM follow_up f
                    WHERE site_id = %(site_id)s AND created_at <= %(made)s
                      AND state IN ('open', 'proposed') AND NOT EXISTS (
                        SELECT FROM follow_up n WHERE n.link_id = f.link_id
                        AND n.revision > f.revision AND n.created_at <= %(made)s))
            SELECT (SELECT count(*) FROM task), (SELECT count(*) FROM task WHERE late),
                   (SELECT count(*) FROM follow), (SELECT count(*) FROM follow WHERE late),
                   (SELECT count(*) FROM care_session WHERE site_id = %(site_id)s
                       AND state IN ('missed', 'cancelled', 'shortened')),
                   (SELECT count(*) FROM adjustment WHERE site_id = %(site_id)s
                       AND state = 'open' AND created_at <= %(made)s),
                   (SELECT count(*) FROM expense WHERE site_id = %(site_id)s
                       AND state = 'open' AND created_at <= %(made)s),
                   (SELECT count(DISTINCT loop_id) FROM loop_hold
                    WHERE site_id = %(site_id)s AND opened_at <= %(made)s
                       AND release_event_id IS NULL)""").one()
        # Nobody has a meter in this proof, so every check still misses its reading.
        unread = ask("""SELECT loop_id, kind FROM loop_check
            WHERE site_id = %(site_id)s ORDER BY 1, 2""").all()
        people = set(
            ask("""SELECT principal_id FROM assignment WHERE site_id = %(site_id)s
                   AND operator_id = %(operator)s AND entity_id IS NULL
                   AND relation = 'manager' AND starts_at <= %(saved)s
                   AND %(saved)s < expires_at
                   AND (revoked_at IS NULL OR revoked_at > %(saved)s)""").scalars()
        )
        got: set[UUID] = set(
            ask("""SELECT recipient_id FROM digest_delivery WHERE digest_id = %(digest)s
                   AND operator_id = %(operator)s AND site_id = %(site_id)s
                   AND entity_id IS NULL""").scalars()
        )
    scanned = sum(bool(c) and set(c) == {"barcode"} for _, c in delivered)
    unused = sum(not c for _, c in delivered)
    total = len(delivered)
    assert {v.metric: (v.numerator, v.denominator) for v in run_.values} == {
        "verified_coverage": (scanned, total),
        "unverified_capture": (total - scanned - unused, total),
        "no_recorded_use": (unused, total),
    }
    assert (run_.week_start, run_.week_end) == (week, week + timedelta(days=6))
    assert content.summary.site_code == str(place) and run_.definition_version == 1
    summary, queue = content.summary, content.queue
    exposure: dict[str, Decimal] = {}
    for case in cases:
        if case.cost is not None:
            exposure[case.currency] = (
                exposure.get(case.currency, Decimal(0)) + case.cost
            )
    assert {e.currency: Decimal(e.minor) for e in summary.exposure} == exposure
    assert (
        summary.outstanding, summary.past_due, summary.opened_in_week,
        summary.without_cost,
    ) == (
        len(cases), sum(c.late for c in cases), sum(c.fresh for c in cases),
        sum(c.cost is None for c in cases),
    )  # fmt: skip
    # A place without an entity has no contracts, so nothing is compared there.
    assert bills == [] and summary.billing.outstanding == 0
    assert set(summary.billing.week.model_dump().values()) == {0}
    assert summary.billing.not_compared == total
    assert (
        queue.handover_tasks.open, queue.handover_tasks.past_due,
        queue.follow_ups.open, queue.follow_ups.past_due, queue.unassigned_sessions,
        queue.stock_decisions, queue.expense_decisions, len(queue.held_loops),
    ) == tuple(waiting)  # fmt: skip
    assert [(m.loop_id, m.kind) for m in queue.missing_readings] == [
        tuple(row) for row in unread
    ]
    late = [at is None or made - at > timedelta(hours=48) for at in last]
    assert [s.stale for s in content.sources] == late
    assert digest.freshness == ("stale" if any(late) else "fresh")
    assert got == people, (got, people)


def verify(admin: Engine, runtime: Engine) -> None:
    scopes = seed(admin)
    bindings = {
        key: Binding(
            subject=str(scope.principal_id),
            role="capture" if key[0] == PRIMARY.principal_id else "manager",
            scope=scope,
        )
        for key, scope in scopes.items()
    }
    down: list[Binding] = []

    class Roles(FixedRoles):
        def allows(self, binding: Binding, action: str) -> bool:
            if binding in down:
                raise PolicyUnavailable
            return super().allows(binding, action)

    access = Access(
        runtime,
        "demo",
        tuple(bindings.values()),
        Roles(),
        patients=PatientKeys(synthetic=True),
    )
    now = datetime.now(UTC)
    week = now.date() - timedelta(days=now.weekday() + 7)

    def book(place: UUID, day: date, count: int, prefix: str) -> list[UUID]:
        nurse = bindings[PRIMARY.principal_id, place]
        content = (
            HEADER
            + "".join(
                f"{prefix}{n},{place},{day},AM,{prefix}{n},HD,PAYER\n"
                for n in range(count)
            )
        ).encode()
        commit_roster(
            access, nurse.subject, nurse, uuid4(), content,
            sha256(content).hexdigest(), day, datetime.now(UTC),
        )  # fmt: skip
        found = read_roster(access, nurse.subject, nurse, day).sessions
        return [s.session_id for s in found]

    def by(person: UUID, place: UUID) -> tuple[Access, str, Binding]:
        binding = bindings[person, place]
        return access, binding.subject, binding

    def latest(person: UUID, place: UUID) -> Digest:
        entry = list_digests(*by(person, place)).digests[0]
        return read_digest(*by(person, place), entry.digest_id)

    def shown(found: Rollup) -> dict[str, tuple[int | None, int | None]]:
        return {v.metric: (v.numerator, v.denominator) for v in found.values}

    for place, used in WEEKS.items():
        sessions = book(place, week + timedelta(days=1), len(used), "RC")
        deliver(admin, scopes[PRIMARY.principal_id, place], sessions,
                week + timedelta(days=1), used)  # fmt: skip
    waiting_work(admin, scopes[PRIMARY.principal_id, BIG])
    with admin.begin() as conn:
        # Two checks of its loop, and nobody read either meter.
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            """INSERT INTO loop_policy (operator_id, site_id, id, loop_id, revision,
               release_minutes) VALUES (%s,%s,%s,%s,1,60)""",
            (OPERATOR, BIG, uuid4(), BIG),
        )
        for kind in ("chlorine", "hardness"):
            conn.exec_driver_sql(
                """INSERT INTO loop_check (operator_id, site_id, loop_id, revision, kind,
                   unit, maximum, max_age_minutes) VALUES (%s,%s,%s,1,%s,'x',1,60)""",
                (OPERATOR, BIG, BIG, kind),
            )
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        # Neither access that ended nor access to another entity gets a digest.
        for entity, start, end in ((None, -2, -1), (uuid4(), -1, 1)):
            person, grant = uuid4(), uuid4()
            conn.exec_driver_sql(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,'manager','v1',
                   now() + %s * interval '1 day', now() + %s * interval '1 day')""",
                (OPERATOR, grant, person, BIG, entity, start, end),
            )
            LOOSE.append(("assignment", grant))
    for person, place in ((EVE, BIG), (EVE, SMALL), (FAY, OTHER)):
        assert run_monday(*by(person, place)) is not None
        recompute(admin, latest(person, place), place)

    # 6 of 9, although the mean of the two rates would be 81%. The third centre is
    # named as missing. The fourth belongs to somebody else and is not mentioned.
    found = read_rollup(*by(EVE, SMALL), week)
    assert shown(found)["verified_coverage"] == (6, 9)
    assert shown(found)["unverified_capture"] == (2, 9)
    assert shown(found)["no_recorded_use"] == (1, 9)
    assert {c.site_id: c.digest_id is None for c in found.centres} == {
        BIG: False,
        SMALL: False,
        LATE: True,
    }
    assert not found.complete and found.values[0].left_out == 1
    assert found.freshness == "stale"
    # Nor is the centre of the other operator, although this person manages it too.
    assert read_rollup(*by(EVE, SECOND.site_id), week).centres[0].site_id == (
        SECOND.site_id
    )
    # The same from every centre of this operator that this person can choose.
    assert read_rollup(*by(EVE, LATE), week) == found
    shared = read_rollup(*by(FAY, OTHER), week)
    assert {c.site_id for c in shared.centres} == {BIG, OTHER}
    assert shown(shared)["verified_coverage"] == (5, 11)
    try:
        read_rollup(*by(PRIMARY.principal_id, BIG), week)
    except PermissionError:
        pass
    else:
        raise AssertionError("Expected denial")
    refused(
        "invalid_week", lambda: read_rollup(*by(EVE, BIG), week + timedelta(days=1))
    )
    empty = read_rollup(*by(EVE, BIG), week - timedelta(days=7))
    assert shown(empty)["verified_coverage"] == (None, None) and empty.waiting is None

    # No answer from the relationship service is not a missing centre.
    down.append(bindings[EVE, BIG])
    try:
        read_rollup(*by(EVE, SMALL), week)
    except PolicyUnavailable:
        pass
    else:
        raise AssertionError("A centre was left out without a word")
    down.clear()

    # A late fact leaves the digest alone. A recount finds the gap, and a revision
    # closes it. The pooled week then uses the revision.
    before = latest(EVE, SMALL)
    more = book(SMALL, week + timedelta(days=2), 3, "RD")
    deliver(admin, scopes[PRIMARY.principal_id, SMALL], more,
            week + timedelta(days=2), [["manual"]] * 3)  # fmt: skip
    # So does work that begins to wait now, and the first reading there.
    waiting_work(admin, scopes[PRIMARY.principal_id, SMALL])
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        reading = uuid4()
        conn.exec_driver_sql(
            """INSERT INTO asset_reading (operator_id, site_id, id, meter_id, value, unit,
               captured_at, actor_id) VALUES (%s,%s,%s,%s,1,'x',now(),%s)""",
            (OPERATOR, SMALL, reading, uuid4(), PRIMARY.principal_id),
        )
        LOOSE.append(("asset_reading", reading))
    assert latest(EVE, SMALL) == before
    recompute(admin, before, SMALL)
    assert read_rollup(*by(EVE, BIG), week) == found
    request = RevisionRequest(
        requested_at=datetime.now(UTC), previous_revision=1, reason="late_sessions"
    )
    revise_digest(*by(EVE, SMALL), uuid4(), week, request)
    after = latest(EVE, SMALL)
    assert after.revision == 2
    recompute(admin, after, SMALL)
    pooled = read_rollup(*by(EVE, BIG), week)
    assert shown(pooled)["verified_coverage"] == (6, 12)
    assert {c.site_id: c.revision for c in pooled.centres}[SMALL] == 2

    # A changed figure cannot hide behind the stored hash or the raw rows.
    for *path, name in (
        ("summary", "run", "values", 0, "numerator"),
        ("summary", "exposure", 0, "minor"),
        ("summary", "outstanding"),
        ("summary", "past_due"),
        ("summary", "without_cost"),
        ("summary", "billing", "outstanding"),
        ("summary", "billing", "not_compared"),
        ("summary", "billing", "week", "overdue"),
        ("queue", "handover_tasks", "past_due"),
        ("queue", "follow_ups", "open"),
        ("queue", "unassigned_sessions"),
        ("queue", "stock_decisions"),
        ("queue", "expense_decisions"),
    ):
        raw = after.model_dump(mode="json")
        part = raw["content"]
        for step in path:
            part = part[step]
        part[name] = type(part[name])(int(part[name]) + 1)
        try:
            recompute(admin, Digest.model_validate_json(json.dumps(raw)), SMALL)
        except AssertionError:
            continue
        raise AssertionError(f"A wrong figure was accepted: {path} {name}")

    # A person who missed the correction has no figure of that centre. The old one is
    # known to be wrong, and the new one was never given to them.
    def fay_manages(active: bool) -> None:
        with admin.begin() as conn:
            conn.exec_driver_sql(
                "UPDATE assignment SET revoked_at = CASE WHEN %s THEN NULL ELSE now() END"
                " WHERE id = %s",
                (active, scopes[FAY, BIG].assignment_id),
            )

    assert shown(read_rollup(*by(FAY, OTHER), week))["verified_coverage"] == (5, 11)
    fay_manages(False)
    revise_digest(*by(EVE, BIG), uuid4(), week, request)
    fay_manages(True)
    missed = read_rollup(*by(FAY, OTHER), week)
    assert shown(missed)["verified_coverage"] == (0, 3)
    assert not missed.complete and missed.values[0].left_out == 1
    assert {c.site_id: (c.superseded, c.revision) for c in missed.centres} == {
        BIG: (True, 1),
        OTHER: (False, 1),
    }
    assert missed.waiting is not None and missed.waiting.expense_decisions == 0

    # When the role at one centre ends, it leaves the pooled week at once.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE assignment SET revoked_at = now() WHERE id = %s",
            (scopes[EVE, BIG].assignment_id,),
        )
    rest = read_rollup(*by(EVE, SMALL), week)
    assert {c.site_id for c in rest.centres} == {SMALL, LATE}
    assert shown(rest)["verified_coverage"] == (1, 4)
    tidy(admin)
    print("Verified digests against the raw rows and one pooled week over centres.")
