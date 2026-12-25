"""Totals of a month: typed once, corrected by a new revision, and kept apart."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope, scoped_transaction
from app.monthly.contracts import MonthRequest, MonthTotals
from app.monthly.service import Recorded, read_months, record_month
from app.sessions.lifecycle import Refused
from tools.ci.services.identity import AVERY, BLAIR, PRIMARY

OPERATOR = PRIMARY.operator_id
HERE, THERE = UUID(int=148_001), UUID(int=148_002)


def verify(admin: Engine, runtime: Engine) -> None:
    people = {}
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("GRANT SELECT, INSERT ON public.month_total TO scope_reader")
        region = run(
            "SELECT region_id FROM site WHERE operator_id = %s AND id = %s",
            (OPERATOR, PRIMARY.site_id),
        ).one()[0]
        for place in (HERE, THERE):
            run(
                "INSERT INTO site VALUES (%s,%s,%s,%s,'UTC')",
                (OPERATOR, place, region, f"MONTH-{place.int % 10}"),
            )
        for n, (person, place, role) in enumerate(
            ((AVERY, HERE, "capture"), (BLAIR, HERE, "manager"),
             (BLAIR, THERE, "manager"))
        ):  # fmt: skip
            grant = UUID(int=148_060 + n)
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,NULL,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (OPERATOR, grant, person, place, role),
            )
            people[person, place] = Binding(
                subject=str(person), role=role,
                scope=Scope(OPERATOR, person, place, None, grant),
            )  # fmt: skip
    access = Access(runtime, "demo", tuple(people.values()), FixedRoles())
    boss, other = people[BLAIR, HERE], people[BLAIR, THERE]
    seen = read_months(access, boss.subject, boss)
    assert not seen.records and seen.definitions == "awaiting_approval"
    month = seen.months[0]

    def typed(
        by: Binding, on: date, previous: int, key: UUID | None = None, **totals: int
    ) -> Recorded:
        return record_month(
            access, by.subject, by, key or uuid4(), on,
            MonthRequest(recorded_at=at, previous_revision=previous,
                         totals=MonthTotals(**totals)),
        )  # fmt: skip

    def refused(code: str, *args: object, **totals: int) -> None:
        try:
            typed(*args, **totals)  # type: ignore[arg-type]
        except Refused as error:
            assert error.code == code, error.code
        else:
            raise AssertionError(f"Not refused: {code}")

    at, key = datetime.now(UTC), uuid4()
    first = typed(boss, month, 0, key, deaths=1, staff=5, staff_trained=4)
    assert first.created and first.result.record.revision == 1
    # The same request again changes nothing.
    again = typed(boss, month, 0, key, deaths=1, staff=5, staff_trained=4)
    assert not again.created and again.result == first.result
    refused("stale_revision", boss, month, 0, deaths=2)
    typed(boss, month, 1, deaths=2)
    (record,) = read_months(access, boss.subject, boss).records
    # The correction replaces the whole form. What it leaves out is unknown again.
    assert (record.revision, record.totals.deaths, record.totals.staff) == (2, 2, None)
    running = (month + timedelta(days=31)).replace(day=1)
    for on in (running, month + timedelta(days=1), month - timedelta(days=400)):
        refused("not_a_full_month", boss, on, 0, deaths=0)

    # Two people type at the same moment. One of them has to look again.
    def race(_: int) -> str:
        try:
            typed(boss, month, 2, deaths=3)
        except Refused as error:
            return error.code
        return "ok"

    with ThreadPoolExecutor(4) as pool:
        ends = sorted(pool.map(race, range(4)))
    assert ends == ["ok"] + ["stale_revision"] * 3

    assert not read_months(access, other.subject, other).records
    nurse = people[AVERY, HERE]
    for use in (
        lambda: read_months(access, nurse.subject, nurse),
        lambda: typed(nurse, month, 3, deaths=0),
    ):
        try:
            use()
        except PermissionError:
            pass
        else:
            raise AssertionError("A nurse reached the totals of a month")
    # The database itself keeps every revision.
    with admin.begin() as conn:
        count: int = conn.exec_driver_sql(
            "SELECT count(*) FROM month_total WHERE site_id = %s", (HERE,)
        ).scalar_one()
    assert count == 3
    for change in ("UPDATE month_total SET deaths = 0", "DELETE FROM month_total"):
        try:
            with admin.begin() as conn:
                conn.exec_driver_sql(change)
        except DBAPIError:
            pass
        else:
            raise AssertionError("A typed total was changed")
    with scoped_transaction(runtime, other.scope) as conn:
        assert (
            conn.exec_driver_sql("SELECT count(*) FROM month_total").scalar_one() == 0
        )
    print("Verified monthly totals, their revisions, races and isolation.")
