"""Prepared figures give the same pages, and only to whom they may be shown now."""

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import Engine, event, text

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import scoped_transaction
from app.jobs import network
from app.jobs.network import due, make_due
from app.network import care, money, prepared, service, supply
from app.patients.keys import PatientKeys
from app.sessions.lifecycle import Refused
from app.stock.availability.service import stock_at
from tools.ci.services.identity import denied, plain_owner
from tools.demo.people import BY_LOGIN, ISSUER

LIVE = (
    ("network", service.read_network),
    ("care", care.read_care),
    ("money", money.read_money),
    ("supply", supply.read_supply),
)
# These move with the clock, also between two live answers.
_MOVES = {"as_of", "oldest_at", "fault_hours", "station_hours"}


def _still(page: Any) -> Any:
    if isinstance(page, dict):
        return {k: _still(v) for k, v in page.items() if k not in _MOVES}
    return [_still(one) for one in page] if isinstance(page, list) else page


def verify_lookups(admin: Engine, runtime: Engine) -> None:
    """The ward finds its own records at once, however many centres there are.

    The rules of access compare the centre as text, so an index that begins with the
    plain number of the centre never helps them.
    """
    with admin.connect() as conn:
        person, issuer, site, session, booking, batch = conn.exec_driver_sql(
            """SELECT p.subject, p.issuer, s.site_id, s.id, s.booking_id, s.batch_id
               FROM care_session s
               JOIN assignment a USING (operator_id, site_id, entity_id)
               JOIN principal p ON p.id = a.principal_id
               WHERE a.relation = 'capture' AND a.revoked_at IS NULL LIMIT 1"""
        ).one()
    access = Access(runtime, str(issuer), (), FixedRoles(), from_database=True)
    binding = next(
        one
        for one in access.held(str(person))
        if (one.role, one.scope.site_id) == ("capture", site)
    )
    wanted = {
        "care_session_number": f"FROM care_session WHERE id = '{session}'",
        "care_session_booking": f"FROM care_session WHERE booking_id = '{booking}'",
        "care_session_line": f"FROM care_session WHERE batch_id = '{batch}' AND line = 2",
        "follow_up_link": f"FROM follow_up WHERE link_id = '{session}'",
    } | {
        f"{table}_centre": f"FROM {table}"
        for table in (
            "care_session", "external_booking", "follow_up", "import_batch",
            "shift_check", "stock_movement",
        )
    }  # fmt: skip
    missed = []
    with scoped_transaction(runtime, binding.scope) as conn:
        # A small table is read whole. This asks for the way of a large one.
        conn.exec_driver_sql("SET LOCAL enable_seqscan = off")
        for index, rest in wanted.items():
            plan = conn.exec_driver_sql("EXPLAIN (COSTS OFF) SELECT * " + rest)
            if index not in "\n".join(plan.scalars()):
                missed.append(index)
    assert not missed, missed
    print("Verified that a centre finds its records without reading the others.")


def verify_disputed(admin: Engine, access: Access, me: str, here: Binding) -> None:
    """A count that differs makes the stock that expires uncertain, also on hold."""

    def unsure() -> dict[UUID, int]:
        page = supply.read_supply(access, me, here)
        return {one.site_id: len(one.expiring_unknown) for one in page.centres}

    def usable() -> dict[str, Any]:
        page = supply.read_supply(access, me, here)
        (one,) = (one for one in page.centres if one.site_id == place)
        return {item.code: item.usable for item in one.items}

    def recalled() -> tuple[str, bool, bool]:
        """What a recall of this lot says about it at its centre."""
        with admin.connect() as conn:
            code: str = conn.exec_driver_sql(
                "SELECT lot_code FROM stock_lot WHERE id = %s", (lot,)
            ).scalar_one()
        found = supply.find_lot(access, me, here, code).found
        (one,) = (one for one in found if one.site_id == place)
        return one.status, one.on_hold, one.amount_unknown

    before = unsure()
    with admin.begin() as conn:
        sql = conn.exec_driver_sql
        # The made-up owner of a difference that a second count will settle.
        sql("SET LOCAL session_replication_role = replica")
        site, lot, case, line, expiry = sql(
            """INSERT INTO variance_case (operator_id, site_id, entity_id, line_id,
                   item_id, business_date, delta, owner, due_at, actor_id)
               SELECT c.operator_id, c.site_id, c.entity_id, c.id, l.item_id,
                      current_date, 5, c.actor_id, now(), c.actor_id
               FROM count_line c
               JOIN count_snapshot p ON p.id = c.snapshot_id
               JOIN stock_lot l ON l.id = c.lot_id AND l.expiry < current_date + 80
               WHERE NOT EXISTS (SELECT FROM variance_case v WHERE v.line_id = c.id)
                 AND NOT EXISTS (
                   SELECT FROM count_line n
                   JOIN count_snapshot q ON q.id = n.snapshot_id
                   WHERE n.lot_id = c.lot_id AND q.cutoff > p.cutoff)
               LIMIT 1
               RETURNING site_id, (SELECT lot_id FROM count_line WHERE id = line_id), id,
                   line_id,
                   (SELECT l.expiry FROM count_line c JOIN stock_lot l ON l.id = c.lot_id
                    WHERE c.id = line_id)"""
        ).one()
    place, late = UUID(str(site)), uuid4()
    with admin.connect() as conn:
        code: str = conn.exec_driver_sql(
            """SELECT i.code FROM stock_lot l JOIN stock_item i ON i.id = l.item_id
               WHERE l.id = %s""",
            (lot,),
        ).scalar_one()
    expected = before | {place: before[place] + 1}
    try:
        assert unsure() == expected
        assert usable()[code] is None
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            conn.exec_driver_sql("DELETE FROM variance_case WHERE id = %s", (case,))
        whole = usable()[code]
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            conn.exec_driver_sql(
                "UPDATE count_line SET observed = observed - 1 WHERE id = %s", (line,)
            )
        # What a count did not find is not usable, also without a review.
        assert usable()[code] == whole - 1
        assert unsure() == expected
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            conn.exec_driver_sql(
                "UPDATE stock_lot SET expiry = current_date - 9 WHERE id = %s", (lot,)
            )
        # It has expired by now, and its status says only that.
        assert unsure() == expected
        assert recalled() == ("expired", False, True)
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            conn.exec_driver_sql(
                """INSERT INTO stock_hold (operator_id, site_id, entity_id, event_id,
                       lot_id, reason, actor_id)
                   SELECT operator_id, site_id, entity_id, %s, lot_id, 'recall', actor_id
                   FROM count_line WHERE id = %s""",
                (late, line),
            )
        assert recalled() == ("expired", True, True)
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            conn.exec_driver_sql(
                "UPDATE count_line SET observed = observed + 1 WHERE id = %s", (line,)
            )
        assert unsure() == before
        assert recalled() == ("expired", True, False)
        # Too few for a review, but they were on the shelf and not on record.
        for more in (2, -2):
            with admin.begin() as conn:
                conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
                conn.exec_driver_sql(
                    "UPDATE count_line SET observed = observed + %s WHERE id = %s",
                    (more, line),
                )
            assert unsure() == (expected if more > 0 else before)
        # Somebody corrected it after an older count, which nobody has seen on the shelf.
        for kind, quantity in (("adjustment", 1), ("waste", -1)):
            with admin.begin() as conn:
                sql = conn.exec_driver_sql
                sql("SET LOCAL session_replication_role = replica")
                if kind == "waste":
                    # Its difference is settled. Then something from before arrives.
                    sql(
                        """INSERT INTO variance_case (operator_id, site_id, entity_id, id,
                               line_id, item_id, business_date, delta, owner, due_at,
                               actor_id, state, confirmed_cause)
                           SELECT operator_id, site_id, entity_id, %s, id, item_id,
                               current_date, 5, actor_id, now(), actor_id, 'closed',
                               'miscount'
                           FROM count_line WHERE id = %s""",
                        (case, line),
                    )
                sql(
                    """INSERT INTO stock_movement (operator_id, site_id, entity_id, id,
                           event_id, line, kind, lot_id, qty_signed, session_id,
                           source_ref, created_at, actor_id)
                       SELECT c.operator_id, c.site_id, c.entity_id, %s, %s, 1, %s,
                           c.lot_id, %s, %s, c.id, p.cutoff - interval '1 hour', c.actor_id
                       FROM count_line c JOIN count_snapshot p ON p.id = c.snapshot_id
                       WHERE c.id = %s""",
                    (late, uuid4(), kind, quantity,
                     uuid4() if kind == "waste" else None, line),
                )  # fmt: skip
            assert unsure() == expected, kind
            with admin.begin() as conn:
                conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
                conn.exec_driver_sql(
                    "DELETE FROM stock_movement WHERE id = %s", (late,)
                )
    finally:
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            conn.exec_driver_sql("DELETE FROM variance_case WHERE id = %s", (case,))
            conn.exec_driver_sql("DELETE FROM stock_movement WHERE id = %s", (late,))
            conn.exec_driver_sql("DELETE FROM stock_hold WHERE event_id = %s", (late,))
            conn.exec_driver_sql(
                "UPDATE stock_lot SET expiry = %s WHERE id = %s", (expiry, lot)
            )
    assert unsure() == before


def verify_one_moment(
    admin: Engine, access: Access, me: str, here: Binding, cover: bool = False
) -> None:
    """The live pages read each centre as it was at one moment, and only with a right."""
    seen: list[tuple[str, str]] = []

    def meanwhile(real: Any) -> Any:
        def call(conn: Any, *given: Any) -> Any:
            def look() -> str:
                found = conn.exec_driver_sql("SELECT pg_current_snapshot()::text")
                return str(found.scalar_one())

            before = look()
            with admin.begin() as other:
                other.exec_driver_sql("UPDATE site SET timezone = timezone")
            seen.append((before, look()))
            return real(conn, *given)

        return call

    with patch.object(supply, "stock_at", meanwhile(stock_at)):
        assert len(supply.read_supply(access, me, here).centres) == 5
    with patch.object(supply, "_lots", meanwhile(supply._lots)):
        supply.find_lot(access, me, here, "L0-SALINE")
    assert len(seen) == 10 and all(one == two for one, two in seen), seen

    # The right to a centre ends while that centre, or the last one, is read.
    other = next(
        one.scope
        for one in access.held(me)
        if one.role == "headoffice" and one.scope.site_id != here.scope.site_id
    )

    ended = other.assignment_id
    if cover:
        # The reader only stands in for somebody whose own right ends.
        ended, person = uuid4(), uuid4()
        with admin.begin() as conn:
            sql = conn.exec_driver_sql
            sql("SET LOCAL session_replication_role = replica")
            sql(
                "INSERT INTO principal VALUES (%s, %s, 'demo', %s)",
                (other.operator_id, person, str(person)),
            )
            sql(
                """INSERT INTO assignment (operator_id, id, principal_id, site_id,
                       entity_id, relation, model_version, starts_at, expires_at)
                   SELECT operator_id, %s, %s, site_id, entity_id, relation,
                       model_version, starts_at, expires_at
                   FROM assignment WHERE id = %s""",
                (ended, person, other.assignment_id),
            )
            sql(
                "UPDATE assignment SET delegated_from = %s WHERE id = %s",
                (ended, other.assignment_id),
            )
            sql(
                """INSERT INTO cover_grant (operator_id, assignment_id, delegate_id,
                       starts_at, ends_at)
                   VALUES (%s, %s, %s, now() - interval '1 hour',
                       now() + interval '1 hour')""",
                (other.operator_id, other.assignment_id, other.principal_id),
            )

    def revoke(value: str) -> None:
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            conn.exec_driver_sql(
                f"UPDATE assignment SET revoked_at = {value} WHERE id = %s",
                (ended,),
            )

    for name, live in (
        *LIVE,
        ("lots", lambda *who: supply.find_lot(who[0], who[1], who[2], "L0-SALINE")),
    ):
        module: Any = supply if name == "lots" else prepared.PAGES[cast(Any, name)]
        step = "_lots" if name == "lots" else "part"
        real = getattr(module, step)
        for at in (1, 5):
            calls: list[int] = []

            def ends(*given: Any, _real: Any = real, _at: int = at) -> Any:
                found = _real(*given)
                calls.append(1)
                if len(calls) == _at:
                    revoke("now()")
                return found

            try:
                with patch.object(module, step, ends):
                    try:
                        page: Any = live(access, me, here)
                    except Refused as refused:
                        assert (refused.status, refused.retry) == (503, "later")
                    else:
                        # It ended before its turn came.
                        shown = page.found if name == "lots" else page.centres
                        assert at == 1, name
                        assert other.site_id not in {one.site_id for one in shown}
            finally:
                revoke("NULL")
    # It ends in the middle of the last check. One statement asks for all centres.
    asked = Access.allowed

    def last(self: Access, bindings: Any, action: str) -> Any:
        found = asked(self, bindings, action)
        revoke("now()")
        return found

    try:
        with patch.object(Access, "allowed", last):
            try:
                supply.read_supply(access, me, here)
            except Refused as refused:
                assert refused.status == 503
            else:
                raise AssertionError("A right that had ended still counted")
    finally:
        revoke("NULL")
    one_statement: list[str] = []

    def noted(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        one_statement.append(statement)

    places = supply.read_supply(access, me, here).centres
    event.listen(access.engine, "before_cursor_execute", noted)
    try:
        service.still_true(access, me, here, places, [])
    finally:
        event.remove(access.engine, "before_cursor_execute", noted)
    assert sum("statement_timestamp" in one for one in one_statement) == 1
    assert "scope_active" in one_statement[-1], one_statement[-1]
    if cover:
        with admin.begin() as conn:
            sql = conn.exec_driver_sql
            sql("SET LOCAL session_replication_role = replica")
            sql(
                "UPDATE assignment SET delegated_from = NULL WHERE id = %s",
                (other.assignment_id,),
            )
            sql(
                "DELETE FROM cover_grant WHERE assignment_id = %s",
                (other.assignment_id,),
            )
            sql("DELETE FROM assignment WHERE id = %s", (ended,))
            sql("DELETE FROM principal WHERE id = %s", (person,))


def verify_own_clock(admin: Engine, access: Access, me: str, here: Binding) -> None:
    """The day of a centre is its own, also when somebody looks from another zone."""
    with admin.begin() as conn:
        site, zone, far, day = conn.exec_driver_sql(
            """SELECT s.id, s.timezone, z.name, timezone(z.name, now())::date
               FROM site s, (VALUES ('Pacific/Midway'), ('Pacific/Kiritimati')) z(name)
               WHERE s.id <> %s
                 AND s.id IN (SELECT site_id FROM assignment WHERE principal_id = %s)
                 AND timezone(z.name, now())::date <> timezone(s.timezone, now())::date
               LIMIT 1""",
            (here.scope.site_id, here.scope.principal_id),
        ).one()
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql("UPDATE site SET timezone = %s WHERE id = %s", (far, site))
    hours: dict[str, Any] = {}
    part = care.part

    def noted(conn: Any, binding: Binding, clock: Any) -> Any:
        hours[str(binding.scope.site_id)] = clock.hours
        return part(conn, binding, clock)

    try:
        with patch.object(care, "part", noted):
            pages: list[Any] = [live(access, me, here) for _, live in LIVE]
        for page in pages:
            (own,) = (
                (o for o in page.centres if o.site_id == site)
                if (page.waiting == 0)
                else (None,)
            )
            assert own is not None or len(page.centres) == 4
            if own is not None and hasattr(own, "today"):
                assert own.today == day, (own.today, day)
        # All clocks are read at one moment, so equal centres have equal hours.
        assert len({one for at, one in hours.items() if at != str(site)}) == 1
        # Its day is not as old as that of the others.
        if pages[1].waiting == 0:
            assert abs(hours[str(site)] - hours[str(here.scope.site_id)]) > 1
        # In another week or month, its figures would not fit into the columns.
        with patch.object(service, "_periods", lambda clock: clock.today):
            for _, live in LIVE:
                page = live(access, me, here)
                assert (len(page.centres), page.waiting) == (4, 1)
                assert site not in {one.site_id for one in page.centres}
    finally:
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            conn.exec_driver_sql(
                "UPDATE site SET timezone = %s WHERE id = %s", (zone, site)
            )


def before_midnight(access: Access, me: str, here: Binding) -> tuple[Binding, Any]:
    """Another centre, and a clock that still says the day before there."""
    asked = str(service.NOW)
    other = next(
        one
        for one in access.held(me)
        if one.scope.site_id != here.scope.site_id and one.role == "headoffice"
    )
    place = other.scope.site_id
    before = text(
        asked.replace(
            "::date AS today", f"::date - (s.id = '{place}')::integer AS today"
        )
    ).bindparams(at=None)
    assert str(before) != asked
    return other, before


def verify_filed(admin: Engine, access: Access, me: str, here: Binding) -> None:
    """A file says itself which role somebody has. The database may call it otherwise."""
    filed = Access(
        access.engine, ISSUER,
        tuple(
            Binding(subject=one.subject, role=one.role, scope=replace(one.scope, relation=None))
            for one in access.held(me)
        ),
        FixedRoles(), patients=PatientKeys(synthetic=True),
    )  # fmt: skip
    mine = next(one for one in filed.held(me) if one.scope == here.scope)

    def call(relation: str) -> None:
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            conn.exec_driver_sql(
                "UPDATE assignment SET relation = %s WHERE principal_id = %s",
                (relation, here.scope.principal_id),
            )

    call("manager")
    try:
        for _, live in LIVE:
            assert len(live(filed, me, mine).centres) == 5
    finally:
        call("headoffice")


def verify_midnight(access: Access, me: str, here: Binding) -> None:
    """Figures from before midnight are never given out as those of the new day."""
    _, before = before_midnight(access, me, here)
    with patch.object(service, "NOW", before):
        for ask in (
            *(partial(live, access, me, here) for _, live in LIVE),
            lambda: supply.find_lot(access, me, here, "ANY"),
        ):
            try:
                ask()
            except Refused as refused:
                assert refused.status == 503
            else:
                raise AssertionError("Figures of the day before were given out")


def verify_job_at_midnight(access: Access, me: str, here: Binding) -> None:
    """The job begins again, with what the database says by then."""
    now = service.NOW
    other, before = before_midnight(access, me, here)
    begun: list[Any] = []
    part = care.part

    def noted(conn: Any, binding: Binding, clock: Any) -> Any:
        begun.append(conn.scalar(text("SELECT now()")))
        service.NOW = now
        return part(conn, binding, clock)

    with patch.object(service, "NOW", before), patch.object(care, "part", noted):
        prepared.make(access, me, other)
    assert len(set(begun)) == 2, begun


def verify(admin: Engine, runtime: Engine, role: str) -> None:
    access = Access(
        runtime, ISSUER, (), FixedRoles(), from_database=True,
        patients=PatientKeys(synthetic=True),
    )  # fmt: skip
    me = str(BY_LOGIN["headoffice"].id)
    here = next(one for one in access.held(me) if one.role == "headoffice")
    verify_disputed(admin, access, me, here)
    verify_own_clock(admin, access, me, here)
    verify_filed(admin, access, me, here)
    verify_midnight(access, me, here)
    # The assignments come from the database, or from the file of an installation.
    listed = Access(
        runtime, ISSUER, access.held(me), FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )  # fmt: skip
    for one in (access, listed):
        verify_one_moment(admin, one, me, here)
    verify_one_moment(admin, access, me, here, cover=True)

    def read(page: Any, subject: str = me, binding: Any = here) -> Any:
        return prepared.read(access, subject, binding, page)

    # Nothing is made up for a centre that has no figures yet.
    assert (read("network").centres, read("network").waiting) == ((), 5)

    # The login of the application can read under the rule, and never write or list.
    for refused in (due, lambda access: make_due(access)):
        with denied("42501"):
            refused(access)
    with admin.begin() as conn:
        rights = Path("db/grants/jobs.sql").read_text(encoding="utf-8")
        conn.exec_driver_sql(rights.replace("{role}", role))
        # A command of the last 30 seconds could still be under way. None of these is.
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            "UPDATE event_audit SET recorded_at = recorded_at - interval '10 minutes'"
        )

    assert len(due(access)) == 5
    assert make_due(access) == (5, 0)
    assert due(access) == []
    # An ordinary owner sees what is ready too. Otherwise the job never ends.
    with plain_owner(admin):
        assert due(access) == []
    for name, live in LIVE:
        made, now = read(name), live(access, me, here)
        assert made.waiting == 0 and made.oldest_at is not None
        assert _still(made.model_dump(mode="json")) == _still(
            now.model_dump(mode="json")
        ), name
        assert now.oldest_at is None

    # Readers of the same centres get one answer, and it is the same one.
    shared, made_up = prepared.Shared(), []
    combined = prepared._combined

    def noted(*given: Any) -> Any:
        made_up.append(given[0])
        return combined(*given)

    def one_answer(_: int) -> bytes:
        return shared.read(access, me, here, "network")

    with patch.object(prepared, "_combined", noted), ThreadPoolExecutor(5) as pool:
        answers = set(pool.map(one_answer, range(10)))
    assert len(answers) == 1 and made_up == list(prepared.PAGES)
    assert _still(json.loads(answers.pop())) == _still(
        read("network").model_dump(mode="json")
    )

    # No page holds a reference to a patient.
    with admin.connect() as conn:
        sql = conn.exec_driver_sql
        assert (
            sql(
                """SELECT count(*) FROM network_figure f
               WHERE EXISTS (SELECT FROM care_session s
                             WHERE f.body::text LIKE '%%' || s.patient_ref || '%%')"""
            ).scalar_one()
            == 0
        )

    # A new record makes its own centre due, and no other.
    first = here.scope
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE network_figure SET computed_at = computed_at - interval '2 minutes'"
        )
        conn.exec_driver_sql(
            """INSERT INTO event_audit (operator_id, site_id, entity_id, actor_id,
                   command_key, action, decision)
               VALUES (%s,%s,%s,%s,gen_random_uuid(),'submit','accepted')""",
            (first.operator_id, first.site_id, first.entity_id, first.principal_id),
        )
    assert [one.site_id for one in due(access)] == [first.site_id]
    # Also for an ordinary owner, who needs a rule of its own to see a command.
    with plain_owner(admin):
        assert [one.site_id for one in due(access)] == [first.site_id]
    assert make_due(access) == (1, 0)
    assert read("care").oldest_at < read("care").as_of - timedelta(minutes=2)

    # Other roles see nothing, not even beside the function.
    others = [
        (login, binding)
        for login in BY_LOGIN
        for binding in access.held(str(BY_LOGIN[login].id))
        if binding.role != "headoffice"
    ]
    assert len({binding.role for _, binding in others}) > 5
    for login, binding in others:
        with denied():
            read("network", str(BY_LOGIN[login].id), binding)
        with denied():
            shared.read(access, str(BY_LOGIN[login].id), binding, "network")
        with scoped_transaction(runtime, binding.scope) as conn:
            stored = conn.exec_driver_sql("SELECT count(*) FROM network_figure")
            assert stored.scalar_one() == 0, login

    # Access that has ended counts at once, although the figures are still stored.
    lost = next(o for o in access.held(me) if o.scope.site_id != first.site_id).scope

    def end(when: str) -> None:
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            conn.exec_driver_sql(
                f"UPDATE assignment SET revoked_at = {when} WHERE id = %s",
                (lost.assignment_id,),
            )

    def sites() -> set[UUID]:
        return {one.site_id for one in read("network").centres}

    def shown() -> list[Any]:
        found: list[Any] = json.loads(one_answer(0))["centres"]
        return found

    assert len(shown()) == 5
    end("now()")
    try:
        assert len(sites()) == 4 and lost.site_id not in sites()
        # Also in the minute in which the answer with five centres is still kept.
        assert len(shown()) == 4
    finally:
        end("NULL")
    assert len(sites()) == 5

    # Stock that expired this morning was still usable in the figures of yesterday.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE network_figure SET day = day - 1 WHERE site_id = %s",
            (first.site_id,),
        )
    assert (len(sites()), read("supply").waiting) == (4, 1)
    assert make_due(access) == (1, 0) and read("supply").waiting == 0
    verify_job_at_midnight(access, me, here)

    # The pages of one centre become ready together, or none of them does.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE network_figure SET day = day - 1 WHERE site_id = %s",
            (first.site_id,),
        )

    def broken(*_: Any) -> Any:
        raise PermissionError

    with patch.object(supply, "part", broken):
        assert make_due(access) == (0, 1)
    assert [read(page).waiting for page in prepared.PAGES] == [1] * 4
    assert make_due(access) == (1, 0)
    assert [read(page).waiting for page in prepared.PAGES] == [0] * 4

    # What somebody writes while the figures are made is in all of them, or in none.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE network_figure SET day = day - 1 WHERE site_id = %s",
            (first.site_id,),
        )
    moments_seen: list[str] = []
    part = care.part

    def look(conn: Any) -> None:
        found = conn.exec_driver_sql("SELECT pg_current_snapshot()::text")
        moments_seen.append(found.scalar_one())

    def meanwhile(conn: Any, *given: Any) -> Any:
        look(conn)
        with admin.begin() as other:
            other.exec_driver_sql("UPDATE network_figure SET format = format")
        look(conn)
        return part(conn, *given)

    with patch.object(care, "part", meanwhile):
        assert make_due(access) == (1, 0)
    assert len(moments_seen) == 2 and len(set(moments_seen)) == 1, moments_seen
    shared = prepared.Shared()
    moments = {
        json.loads(shared.read(access, me, here, page))["as_of"]
        for page in prepared.PAGES
    }
    assert len(moments) == 1

    # The first account of a place can be refused. Then the next one makes the figures.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE network_figure SET day = day - 1 WHERE site_id = %s",
            (first.site_id,),
        )
    (place,) = due(access)
    assert place.accounts == [me]
    second = SimpleNamespace(**{**place._mapping, "accounts": ["nobody", me]})
    with patch.object(network, "due", lambda _: [second]):
        assert make_due(access) == (1, 0)

    # Figures of another version or of another week are not shown as today's.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE network_figure SET day = day - 40 WHERE site_id = %s",
            (first.site_id,),
        )
    assert (len(sites()), read("network").waiting) == (4, 1)
    assert make_due(access) == (1, 0) and len(sites()) == 5
    print("Verified prepared figures against the live pages, with access and changes.")
    verify_lookups(admin, runtime)
