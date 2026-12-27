"""Exercise count snapshots and variance cases under real grants and locks.

Runs after the serial use proof on the same disposable database.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import partial
from time import monotonic
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, create_engine, event, text

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import scoped_transaction
from app.sessions.lifecycle import Refused
from app.stock.catalogue.service import Catalogue
from app.stock.counts.contracts import CountLine, CountRequest, VarianceCase
from app.stock.counts.rules import VariancePolicy
from app.stock.counts.service import (
    Counted,
    read_cases,
    read_count,
    record_count,
)
from tools.ci.services.identity import COVER, PRIMARY, SECOND, SITE_ONLY, X, denied

# The fixture's threshold is 2,000 rupees in paise.
POLICY = VariancePolicy(value_threshold_minor=200_000, currency="INR")
TABLES = (
    "count_snapshot",
    "snapshot_movement",
    "count_line",
    "variance_case",
    "variance_reason",
    "stock_movement",
    "observation",
    "command_receipt",
    "event_outbox",
)
# Each item has one lot and one receipt of the listed quantity.
RECEIVED = {
    "low5": "100", "low6": "100", "big": "140", "exact": "10", "under": "10",
    "nocost": "10", "day28": "10", "day29": "10", "open": "10", "both": "140",
    "late": "10", "race": "10",
}  # fmt: skip
ITEMS = {name: UUID(int=50_000 + n) for n, name in enumerate(RECEIVED)}
LOTS = {name: UUID(int=51_000 + n) for n, name in enumerate(RECEIVED)}


def refused(code: str, call: Callable[[], object]) -> Refused:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return error
    raise AssertionError(f"Expected {code}")


def seed(admin: Engine, runtime: Engine) -> None:
    with admin.begin() as conn:
        conn.exec_driver_sql("""
            GRANT SELECT, INSERT ON public.count_snapshot, public.snapshot_movement,
                public.count_line, public.variance_case, public.variance_reason
                TO scope_reader
        """)
    catalogue = Catalogue(runtime)
    for n, (name, quantity) in enumerate(RECEIVED.items()):
        item, base = ITEMS[name], 52_000 + n * 10
        catalogue.add_item(PRIMARY, item, f"COUNT-{name}", "each")
        catalogue.add_conversion(PRIMARY, UUID(int=base), item, 1, "each", "1")
        catalogue.receive(
            PRIMARY, UUID(int=base + 1), "supplier", f"COUNT-GRN-{n}", UUID(int=base + 2),
            item, UUID(int=base), quantity, LOTS[name], f"COUNT-{name}", None,
            UUID(int=base + 3),
        )  # fmt: skip


def verify(admin: Engine, runtime: Engine) -> None:
    seed(admin, runtime)
    bindings = tuple(
        Binding(subject=str(scope.principal_id), role="capture", scope=scope)
        for scope in (PRIMARY, COVER, SECOND, SITE_ONLY)
    )
    primary, cover, other_operator, site_only = bindings
    access = Access(runtime, "demo", bindings, FixedRoles())
    counter = iter(range(55_000, 60_000))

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

    def request(at: datetime | None = None, **lines: Any) -> CountRequest:
        """Each line is observed, or observed with cost and reported cause."""
        body = []
        for name, value in lines.items():
            observed, cost, cause = (
                value if isinstance(value, tuple) else (value, 1, None)
            )
            body.append(
                dict(
                    item_id=ITEMS[name],
                    lot_id=LOTS[name],
                    observed=observed,
                    unit_cost=None
                    if cost is None
                    else dict(minor=cost, currency="INR"),
                    reported_cause=cause,
                )
            )
        return CountRequest.model_validate({"counted_at": at or now(), "lines": body})

    def count(
        body: CountRequest,
        command: UUID | None = None,
        binding: Binding = primary,
        policy: VariancePolicy | None = POLICY,
    ) -> Counted:
        return record_count(
            access, binding.subject, binding, command or key(), body, policy
        )

    def cases(binding: Binding = primary, **page: Any) -> dict[str, VarianceCase]:
        found = read_cases(access, binding.subject, binding, **page)
        return {case.item_code.removeprefix("COUNT-"): case for case in found.cases}

    def by_name(done: Counted) -> dict[str, CountLine]:
        return {
            line.item_code.removeprefix("COUNT-"): line
            for line in done.result.count.lines
        }

    # Earlier confirmed causes, exactly 28 and 29 site days before today. Only a
    # later decision may confirm a cause, so the fixture sets it as the owner.
    for name, age in (("day28", 28), ("day29", 29)):
        at = now() - timedelta(days=age)
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            conn.exec_driver_sql(
                """UPDATE stock_movement SET created_at=%s WHERE lot_id=%s""",
                (at - timedelta(hours=1), LOTS[name]),
            )
        count(request(at, **{name: ("3", 1, None)}))
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            assert (
                conn.exec_driver_sql(
                    "UPDATE variance_case SET confirmed_cause='miscount' WHERE item_id=%s",
                    (ITEMS[name],),
                ).rowcount
                == 1
            )

    # Nothing survives a fault after any write.
    faulty = request(big="128")
    for table in (
        "count_snapshot",
        "snapshot_movement",
        "count_line",
        "variance_case",
        "variance_reason",
        "event_outbox",
    ):
        rolled_back(runtime, table, lambda: count(faulty), counts)

    # One count, every boundary, one case for each line that needs one.
    before, command = counts(), key()
    body = request(
        low5="95",
        low6="94",
        big="128",
        exact=("6", 50_000, None),
        under=("6", 49_999, None),
        nocost=("9", None, None),
        day28=("9", 1, "miscount"),
        day29=("9", 1, "miscount"),
    )
    done = count(body, command)
    assert done.created
    lines = by_name(done)
    assert {name: (line.expected, line.delta) for name, line in lines.items()} == {
        "low5": ("100", "-5"),
        "low6": ("100", "-6"),
        "big": ("140", "-12"),
        "exact": ("10", "-4"),
        "under": ("10", "-4"),
        "nocost": ("10", "-1"),
        "day28": ("10", "-1"),
        "day29": ("10", "-1"),
    }
    assert lines["exact"].exposure_minor == "200000"
    assert lines["nocost"].exposure_minor is None
    ours = [case for case in cases().values() if case.count_id == command]
    assert {case.item_code.removeprefix("COUNT-"): case.reasons for case in ours} == {
        "low6": ("quantity",),
        "big": ("quantity",),
        "exact": ("value",),
        "nocost": ("missing_cost",),
        "day28": ("repeat_cause",),
    }
    assert {name for name, line in lines.items() if line.case_id} == {
        case.item_code.removeprefix("COUNT-") for case in ours
    }
    assert all(case.owner_id == PRIMARY.principal_id for case in ours)
    assert all(case.due_at - case.counted_at == timedelta(days=7) for case in ours)
    accepted = dict(observation=1, command_receipt=1, event_outbox=1)
    grew(
        before, count_snapshot=1, snapshot_movement=8, count_line=8, variance_case=5,
        variance_reason=5, **accepted,
    )  # fmt: skip
    before = counts()
    again = count(body, command)
    assert not again.created and again.result == done.result
    refused("command_conflict", lambda: count(request(big="127"), command))
    grew(before)

    # Several reasons still make one case, whoever counts.
    first = count(request(both=("139", None, None)), policy=None)
    assert by_name(first)["both"].case_id
    repeat = count(request(both=("128", 60_000, "miscount")), binding=cover)
    (case,) = [
        c for c in cases().values() if c.count_id == repeat.result.count.count_id
    ]
    assert case.reasons == ("quantity", "unexplained_repeat", "value")
    assert (case.exposure_minor, case.owner_id) == ("720000", COVER.principal_id)
    with admin.connect() as conn:
        assert set(
            conn.exec_driver_sql(
                """SELECT code FROM variance_reason r JOIN variance_case c ON c.id=r.case_id
                   JOIN count_line l ON l.id=c.line_id WHERE l.snapshot_id=%s""",
                (first.result.count.count_id,),
            ).scalars()
        ) == {"missing_cost", "missing_threshold"}
    level = count(request(open="10"))
    assert by_name(level)["open"].case_id is None

    # A movement after the cutoff is left out. One that happened before it but
    # arrived later is reported and never rewrites the count.
    cutoff = now()
    post_late(runtime, "4", 54_010)
    early = count(request(cutoff, late="10"))
    line = by_name(early)["late"]
    assert (line.expected, line.movements, line.late_movements) == ("10", 1, 0)
    version = early.result.count.source_version
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            "UPDATE stock_movement SET created_at=%s WHERE source_ref=%s",
            (cutoff - timedelta(minutes=1), UUID(int=54_013)),
        )
    seen = read_count(access, primary.subject, primary, early.result.count.count_id)
    assert (seen.lines[0].expected, seen.lines[0].late_movements) == ("10", 1)
    assert seen.source_version == version
    recount = count(request(late="14"))
    assert by_name(recount)["late"].movements == 2
    assert by_name(recount)["late"].delta == "0"
    assert recount.result.count.source_version != version

    before = counts()
    refused(
        "time_in_future", lambda: count(request(now() + timedelta(hours=1), big="1"))
    )
    wrong = request(big="1")
    swapped = wrong.lines[0].model_copy(update={"lot_id": LOTS["low5"]})
    error = refused(
        "unknown_lot", lambda: count(wrong.model_copy(update={"lines": (swapped,)}))
    )
    assert error.fields == ("lines.0",)
    dollars = VariancePolicy(value_threshold_minor=1, currency="USD")
    refused("currency_mismatch", lambda: count(request(big="1"), policy=dollars))
    for binding in (other_operator, site_only):
        refused("unknown_lot", partial(count, request(big="1"), binding=binding))
        refused(
            "not_found",
            partial(read_count, access, binding.subject, binding, command),
        )
        assert cases(binding) == {}
    grew(before)

    # Pages cover every open case once, the earliest due first. Three lots were counted
    # again, so their older cases are history: still on record, and no open work.
    with admin.connect() as conn:
        assert (
            conn.scalar(text("SELECT count(*) FROM variance_case WHERE state='open'"))
            == 9
        )
    walked: list[UUID] = []
    due: list[datetime] = []
    cursor = None
    while True:
        page = read_cases(access, primary.subject, primary, cursor=cursor, limit=2)
        walked += [c.case_id for c in page.cases]
        due += [c.due_at for c in page.cases]
        assert page.open_cases == 6
        cursor = page.next_cursor
        if cursor is None:
            break
    assert len(walked) == len(set(walked)) == 6 and due == sorted(due)

    # Two counts at once take turns, so exactly one sees the other as history.
    with ThreadPoolExecutor(2) as pool:
        pair = list(
            pool.map(
                lambda _: count(request(race=("3", 1, None))), range(2), timeout=20
            )
        )
    with admin.connect() as conn:
        found: list[int] = sorted(
            conn.exec_driver_sql(
                """SELECT count(r.code) FROM variance_reason r
                   JOIN variance_case c ON c.id=r.case_id WHERE c.item_id=%s
                   GROUP BY c.id""",
                (ITEMS["race"],),
            ).scalars()
        )
    assert len({p.result.count.count_id for p in pair}) == 2 and found == [1, 2]

    database_rules(admin, runtime, done.result.count.count_id)
    with admin.connect() as conn:
        # A count never moves stock, and every expected value is reproducible.
        assert conn.exec_driver_sql(
            "SELECT sum(qty_signed) FROM stock_movement WHERE lot_id=%s", (LOTS["big"],)
        ).scalar_one() == Decimal(140)
        assert (
            conn.exec_driver_sql("""
                SELECT count(*) FROM count_line l WHERE l.expected <> (
                    SELECT coalesce(sum(m.qty_signed), 0) FROM snapshot_movement s
                    JOIN stock_movement m ON m.id=s.movement_id
                    WHERE s.snapshot_id=l.snapshot_id AND m.lot_id=l.lot_id)
            """).scalar_one()
            == 0
        )
    # The total and the listed cases describe the same moment.
    pending = True

    def inject(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
        nonlocal pending
        if pending and "FROM public.variance_case" in statement:
            pending = False
            with ThreadPoolExecutor(1) as other:
                body = request(race=("4", 1, None))
                other.submit(count, body).result(timeout=20)

    event.listen(runtime, "after_cursor_execute", inject)
    try:
        page = read_cases(access, primary.subject, primary, limit=200)
    finally:
        event.remove(runtime, "after_cursor_execute", inject)
    assert not pending and page.open_cases == len(page.cases), page.open_cases
    assert read_cases(access, other_operator.subject, other_operator).open_cases == 0
    print(
        "Verified stock counts, frozen cutoffs, variance reasons, races and isolation."
    )
    many_cases(admin, runtime, access, primary)


def many_cases(
    admin: Engine, runtime: Engine, access: Access, primary: Binding
) -> None:
    """The list stays far below the time limit of the service, without statistics too."""
    limited = create_engine(
        runtime.url, connect_args={"options": "-c statement_timeout=3000"}
    )
    # Each copy is about a lot of its own. Of one lot, only the last count is open work.
    tables = {
        "stock_lot": "'id', n.new_lot, 'lot_code', n.new_lot::text",
        "count_snapshot": "'id', n.new_head, 'event_id', n.new_event",
        "count_line": "'id', n.new_line, 'snapshot_id', n.new_head,"
        " 'lot_id', n.new_lot",
        "variance_case": "'id', n.new_case, 'line_id', n.new_line",
        "variance_reason": "'case_id', n.new_case",
    }
    before = read_cases(access, primary.subject, primary).open_cases
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("SET LOCAL session_replication_role = replica")
        run("""CREATE TABLE copied AS SELECT gen_random_uuid() AS new_head,
                gen_random_uuid() AS new_line, gen_random_uuid() AS new_case,
                gen_random_uuid() AS new_event, gen_random_uuid() AS new_lot
                FROM generate_series(1, 800)""")
        model = """SELECT c.id, c.line_id, l.snapshot_id, l.lot_id FROM variance_case c
            JOIN count_line l ON l.id = c.line_id
            JOIN variance_reason r ON r.case_id = c.id
            WHERE c.state = 'open' AND c.entity_id = %s ORDER BY c.id LIMIT 1"""
        case, line, head, lot = run(model, (X,)).one()
        for table, changed in tables.items():
            columns = ", ".join(
                run(
                    """SELECT column_name FROM information_schema.columns
                       WHERE table_schema = 'public' AND table_name = %s
                         AND is_generated = 'NEVER' ORDER BY ordinal_position""",
                    (table,),
                ).scalars()
            )
            key, value = {
                "stock_lot": ("id", lot),
                "count_snapshot": ("id", head),
                "count_line": ("id", line),
                "variance_case": ("id", case),
                "variance_reason": ("case_id", case),
            }[table]
            run(
                f"""INSERT INTO {table} ({columns}) SELECT {columns}
                    FROM copied n, LATERAL (SELECT p.* FROM jsonb_populate_record(
                        NULL::{table}, (SELECT to_jsonb(t) FROM {table} t
                            WHERE {key} = %s LIMIT 1)
                        || jsonb_build_object({changed})) p) made""",
                (value,),
            )
    try:
        crowded = Access(limited, "demo", access.bindings, FixedRoles())
        began = monotonic()
        page = read_cases(crowded, primary.subject, primary)
        assert (took := monotonic() - began) < 1, took
        assert (page.open_cases, len(page.cases)) == (before + 800, 100)
    finally:
        limited.dispose()
        with admin.begin() as conn:
            run = conn.exec_driver_sql
            run("SET LOCAL session_replication_role = replica")
            run(
                "DELETE FROM variance_reason t USING copied n WHERE t.case_id = n.new_case"
            )
            run("DELETE FROM variance_case t USING copied n WHERE t.id = n.new_case")
            run("DELETE FROM count_line t USING copied n WHERE t.id = n.new_line")
            run("DELETE FROM count_snapshot t USING copied n WHERE t.id = n.new_head")
            run("DROP TABLE copied")


def post_late(runtime: Engine, quantity: str, base: int) -> None:
    """Allocate a further receipt to the existing lot."""
    index = list(RECEIVED).index("late")
    scope = dict(
        operator=PRIMARY.operator_id, site=PRIMARY.site_id, entity=X, key=str(X),
        actor=PRIMARY.principal_id, item=ITEMS["late"], lot=LOTS["late"], qty=quantity,
        conversion=UUID(int=52_000 + index * 10), receipt=UUID(int=base + 1),
        line=UUID(int=base + 2), allocation=UUID(int=base + 3),
    )  # fmt: skip
    with scoped_transaction(runtime, PRIMARY) as conn:
        for statement in (
            """INSERT INTO goods_receipt (operator_id,site_id,entity_id,id,source,external_ref,actor_id)
               VALUES (:operator,:site,:entity,:receipt,'supplier','COUNT-LATE',:actor)""",
            """INSERT INTO receipt_line (operator_id,site_id,entity_key,id,receipt_id,line,item_id,
               conversion_id,input_qty,base_qty,actor_id)
               VALUES (:operator,:site,:key,:line,:receipt,1,:item,:conversion,:qty,:qty,:actor)""",
            """INSERT INTO lot_receipt (operator_id,site_id,entity_key,id,line_id,item_id,lot_id,qty,actor_id)
               VALUES (:operator,:site,:key,:allocation,:line,:item,:lot,:qty,:actor)""",
        ):
            conn.execute(text(statement), scope)


def database_rules(admin: Engine, runtime: Engine, count_id: UUID) -> None:
    """The database refuses what the service would never send."""
    with admin.connect() as conn:
        line = conn.exec_driver_sql(
            """SELECT l.id, s.business_date, s.event_id FROM count_line l
               JOIN count_snapshot s ON s.id=l.snapshot_id
               WHERE s.id=%s AND l.lot_id=%s""",
            (count_id, LOTS["low5"]),
        ).one()
    base = dict(
        operator=PRIMARY.operator_id, site=PRIMARY.site_id, entity=X,
        actor=PRIMARY.principal_id, stranger=UUID(int=1), count=count_id, line=line.id,
        day=line.business_date, open=LOTS["open"], open_item=ITEMS["open"],
        low5=ITEMS["low5"], big=LOTS["big"],
    )  # fmt: skip
    case = """INSERT INTO variance_case (operator_id,site_id,entity_id,line_id,item_id,
        business_date,delta,owner,due_at,actor_id{extra})
        VALUES (:operator,:site,:entity,:line,:low5,:day,{delta},:actor,
        now()+interval '1 day',{actor}{value})"""
    counted = """INSERT INTO count_line (operator_id,site_id,entity_id,snapshot_id,line,item_id,
        lot_id,expected,observed,actor_id)
        VALUES (:operator,:site,:entity,:count,99,:open_item,:open,{expected},1,:actor)"""
    good = dict(delta="-5", actor=":actor", extra="", value="")
    attempts = [
        ("23514", counted.format(expected=10)),
        ("23514", case.format(**{**good, "delta": "-4"})),
        ("42501", case.format(**{**good, "actor": ":stranger"})),
        (
            "23514",
            case.format(
                **{**good, "extra": ",confirmed_cause", "value": ",'miscount'"}
            ),
        ),
        ("42501", "UPDATE count_line SET observed=0"),
        ("42501", "DELETE FROM snapshot_movement"),
        ("42501", "UPDATE variance_case SET confirmed_cause='miscount'"),
    ]
    for code, statement in attempts:
        with denied(code), scoped_transaction(runtime, PRIMARY) as conn:
            conn.execute(text(statement), base)
    # A lot's members are fixed once its line exists.
    add_member = """INSERT INTO snapshot_movement
        (operator_id,site_id,entity_id,snapshot_id,movement_id,actor_id)
        SELECT :operator,:site,:entity,:count,m.id,:actor FROM stock_movement m
        WHERE m.lot_id=:big LIMIT 1"""
    with denied("23514"), scoped_transaction(runtime, PRIMARY) as conn:
        conn.execute(text(add_member), base)
    # The same statements with correct facts are accepted.
    with scoped_transaction(runtime, PRIMARY) as conn:
        assert conn.execute(text(case.format(**good)), base).rowcount == 1
        assert conn.execute(text(counted.format(expected=0)), base).rowcount == 1
        conn.rollback()


def rolled_back(
    runtime: Engine,
    table: str,
    call: Callable[[], object],
    counts: Callable[[], dict[str, int]],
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
        if statement.lstrip().startswith(f"INSERT INTO public.{table}"):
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
