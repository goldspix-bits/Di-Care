"""Prove what a later review of counts, availability and corrections asked for."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from time import monotonic, sleep
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from app.centre.handover.service import read_shift
from app.identity.access import Access, Binding, FixedRoles
from app.identity.proof import Evidence, issue_proof
from app.identity.scope import Scope, scoped_transaction
from app.patients.keys import PatientKeys
from app.sessions.lifecycle import Refused
from app.sessions.service import commit_roster, read_roster
from app.stock.availability.contracts import (
    CancelRequest,
    LiftRequest,
    ReceiveRequest,
    ReserveRequest,
    SendRequest,
    StockHoldRequest,
)
from app.stock.availability.service import (
    _STOCK,
    cancel_reservation,
    hold_lot,
    lift_hold,
    read_availability,
    receive_transfer,
    reserve,
    send_transfer,
    stock_at,
)
from app.stock.catalogue.service import Catalogue
from app.stock.counts.contracts import CountRequest
from app.stock.counts.rules import VariancePolicy
from app.stock.counts.service import cases_at, read_cases, record_count
from app.stock.decisions.contracts import AdjustmentRequest, DecisionRequest
from app.stock.decisions.service import (
    decide_adjustment,
    read_adjustments,
    request_adjustment,
)
from app.stock.planning import service as planning
from app.stock.planning.service import _DIALYZERS, _FOR_DAY, read_plan
from app.stock.reuse.contracts import DiscardRequest
from app.stock.reuse.service import discard
from tools.ci.services.identity import BLAIR, PRIMARY, denied

ITEM, UNIT, DREW, COUNTS, CHECKS, STANDS_IN = (
    UUID(int=n) for n in range(185_001, 185_007)
)
NAMES = (
    "small", "late", "send", "hold", "wait", "held", "labels", "cover", "order", "old",
    "race", "behind", "soon",
)  # fmt: skip
LOTS = {name: UUID(int=185_020 + n) for n, name in enumerate(NAMES)}
OWNER = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)
# High enough that a small difference opens no case.
POLICY = VariancePolicy(value_threshold_minor=1_000_000, currency="INR")
HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
WAITING = """SELECT count(*) FROM pg_stat_activity
    WHERE datname = current_database() AND wait_event_type = 'Lock'"""


def waiting(admin: Engine) -> bool:
    """Each look needs its own transaction, because one transaction sees one state."""
    with admin.connect() as conn:
        return bool(conn.exec_driver_sql(WAITING).scalar_one())


def refused(code: str, call: Callable[[], object]) -> Refused:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return error
    raise AssertionError(f"Expected {code}")


def now(ago: float = 0) -> datetime:
    return datetime.now(UTC) - timedelta(minutes=ago)


def seed(admin: Engine, runtime: Engine) -> None:
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run(
            "INSERT INTO principal VALUES (%s,%s,'demo',%s)",
            (OWNER[0], DREW, str(DREW)),
        )
        for grant, person, relation in (
            (COUNTS, DREW, "capture"),
            (CHECKS, BLAIR, "checker"),
        ):
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (OWNER[0], grant, person, *OWNER[1:], relation),
            )
        if not run(
            """SELECT EXISTS (SELECT FROM assignment WHERE relation = 'warehouse'
               AND principal_id = %s AND expires_at > now())""",
            (PRIMARY.principal_id,),
        ).scalar_one():
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,'warehouse','v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (OWNER[0], uuid4(), PRIMARY.principal_id, *OWNER[1:]),
            )
    catalogue = Catalogue(runtime)
    catalogue.add_item(PRIMARY, ITEM, "TRUTH-0", "each")
    catalogue.add_conversion(PRIMARY, UNIT, ITEM, 1, "each", "1")
    for n, (name, lot) in enumerate(LOTS.items()):
        quantity = {"held": "2", "labels": "2"}.get(name, "10")
        receipt = UUID(int=185_060 + n)
        catalogue.receive(
            PRIMARY, uuid4(), "supplier", f"TRUTH-GRN-{n}", uuid4(), ITEM, UNIT,
            quantity, lot, f"TRUTH-{n}", date(2099, 1, 1), receipt,
        )  # fmt: skip
        if name in ("held", "labels"):
            for k in range(2):
                catalogue.issue_label(
                    PRIMARY, uuid4(), f"TRUTH-{name}-{k}", "OPERATOR", 1, "WAREHOUSE",
                    lot, receipt,
                )  # fmt: skip
    with admin.begin() as conn:
        # Received two hours ago, so that a count from before now has something.
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            "UPDATE stock_movement SET created_at=now()-interval '2 hours'"
            " WHERE lot_id = ANY(%s)",
            (list(LOTS.values()),),
        )


def large(admin: Engine) -> None:
    """A busy centre reads its stock well before the limit of three seconds.

    400 lots, 20,000 labels, 20,000 movements and 10,000 counts, which are taken back
    at the end.
    """

    def many(table: str, times: int, source: str, **changes: str) -> str:
        columns: Any = conn.execute(
            text("""SELECT column_name FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = :table
                  AND is_generated = 'NEVER' AND is_identity = 'NO'"""),
            {"table": table},
        ).scalars()
        chosen = {name: changes.get(name, f"s.{name}") for name in columns}
        return f"""INSERT INTO {table} ({", ".join(chosen)})
            SELECT {", ".join(chosen.values())} FROM (
                SELECT * FROM {table} WHERE {source} LIMIT 1) s,
                generate_series(1, {times}) g"""

    lot = "('00000000-0000-4000-9000-' || lpad((g % 400 + 1)::text, 12, '0'))::uuid"
    number = "('00000000-0000-4000-9{}00-' || lpad(g::text, 12, '0'))::uuid"
    with admin.connect() as conn:
        run = conn.exec_driver_sql
        run("SET LOCAL session_replication_role = replica")
        run("SET LOCAL statement_timeout = '10s'")
        held, order = LOTS["held"], LOTS["order"]
        case, head = run(
            """SELECT c.id, l.snapshot_id FROM variance_case c
               JOIN count_line l ON l.id = c.line_id WHERE l.lot_id = %s LIMIT 1""",
            (LOTS["old"],),
        ).one()
        for sql in (
            many("stock_lot", 400, f"id = '{order}'", id=lot, lot_code="'L' || g"),
            many("stock_movement", 20_000, f"lot_id = '{order}' AND kind = 'receipt'",
                 id="gen_random_uuid()", source_ref="gen_random_uuid()", lot_id=lot),
            many("serial_unit", 20_000, f"lot_id = '{held}'", id="gen_random_uuid()",
                 serial="'S' || g", normalized_serial="'S' || g", lot_id=lot,
                 state="CASE WHEN g % 20 < 2 THEN 'HELD' ELSE 'AVAILABLE' END"),
            many("count_snapshot", 10_000, f"id = '{head}'", id=number.format("a"),
                 event_id="gen_random_uuid()"),
            many("count_line", 10_000, f"snapshot_id = '{head}'", id=number.format("b"),
                 snapshot_id=number.format("a"), lot_id=lot),
            many("variance_case", 2_000, f"id = '{case}'", id=number.format("c"),
                 line_id=number.format("b")),
        ):  # fmt: skip
            conn.execute(text(sql))
        for query in (_STOCK, _DIALYZERS, _FOR_DAY):
            began = monotonic()
            conn.execute(query, {"day": date(2098, 1, 1)}).all()
            took = monotonic() - began
            assert took < 1.5, (took, str(query))
        began = monotonic()
        assert cases_at(conn, now(-1))
        assert (took := monotonic() - began) < 1.5, took
        conn.rollback()


def verify(admin: Engine, runtime: Engine) -> None:
    seed(admin, runtime)
    avery = Binding(subject=str(PRIMARY.principal_id), role="capture", scope=PRIMARY)
    drew, checker = (
        Binding(
            subject=str(person),
            role=role,
            scope=Scope(OWNER[0], person, *OWNER[1:], grant),
        )
        for person, role, grant in (
            (DREW, "capture", COUNTS),
            (BLAIR, "checker", CHECKS),
        )
    )

    def access(by: Binding) -> tuple[Access, str, Binding]:
        keys = PatientKeys(synthetic=True)
        return (
            Access(runtime, "demo", (by,), FixedRoles(), patients=keys),
            by.subject,
            by,
        )

    def owner_sql(sql: str, *params: object) -> None:
        with admin.begin() as conn:
            conn.exec_driver_sql(sql, params)

    def count(name: str, observed: str, ago: float = 0) -> tuple[UUID, UUID | None]:
        line = dict(
            item_id=ITEM, lot_id=LOTS[name], observed=observed,
            unit_cost=dict(minor=100, currency="INR"),
        )  # fmt: skip
        body = CountRequest.model_validate({"counted_at": now(ago), "lines": [line]})
        found = record_count(*access(drew), uuid4(), body, POLICY).result.count
        return found.count_id, found.lines[0].case_id

    def stock(name: str) -> tuple[str, str | None]:
        items = read_availability(*access(avery)).items
        (row,) = [r for i in items for r in i.lots if r.lot_id == LOTS[name]]
        return row.status, row.usable

    def set_aside(name: str, quantity: str, minutes: float = 60) -> UUID:
        return reserve(
            *access(avery), uuid4(),
            ReserveRequest(
                reserved_at=now(), lot_id=LOTS[name], quantity=quantity,
                source_ref=uuid4(), expires_at=now(-minutes),
            ),
        ).result.id  # fmt: skip

    def ask(case: UUID | None, by: Binding = drew) -> UUID:
        assert case is not None
        body = AdjustmentRequest(
            requested_at=now(), cause="breakage", evidence_ref="form/12"
        )
        done = request_adjustment(*access(by), uuid4(), case, body)
        return done.result.adjustment.adjustment_id

    def approve(target: UUID) -> object:
        with scoped_transaction(runtime, checker.scope) as conn:
            proof = issue_proof(
                conn, checker.scope, "stock.adjustment.decide",
                f"adjustment/{target}", Evidence("mfa", now()),
            ).proof_id  # fmt: skip
        body = DecisionRequest.model_validate(
            dict(decided_at=now(), verdict="approve", reason="checked", proof_id=proof)
        )
        return decide_adjustment(*access(checker), uuid4(), target, body)

    # One unit too few is no case, but it is not there to be promised either.
    _, case = count("small", "9")
    assert case is None and stock("small") == ("usable", "9")
    refused("insufficient_stock", lambda: set_aside("small", "10"))
    set_aside("small", "9")

    # Ten bags are set aside for one session, and then the count finds only nine.
    # The plan and the shift of that day have nine, for that session too.
    day, bags, lot, unit, kit = date(2098, 3, 3), *(uuid4() for _ in range(4))
    catalogue = Catalogue(runtime)
    catalogue.add_item(PRIMARY, bags, "TRUTH-BAG", "each")
    catalogue.add_conversion(PRIMARY, unit, bags, 1, "each", "1")
    catalogue.receive(
        PRIMARY, uuid4(), "supplier", "TRUTH-BAG", uuid4(), bags, unit, "10",
        lot, "TRUTH-BAG", date(2099, 1, 1), uuid4(),
    )  # fmt: skip
    catalogue.add_recipe(PRIMARY, kit, "TRUTH-KIT", 1, [(uuid4(), bags, "1")])
    roster = f"{HEADER}truth-1,{PRIMARY.site_id},{day},AM,P-truth,HD,PAYER\n".encode()
    hash = sha256(roster).hexdigest()
    commit_roster(*access(avery), uuid4(), roster, hash, day, now())
    (booked,) = read_roster(*access(avery), day).sessions

    def there() -> tuple[str | None, int | None]:
        kits = read_plan(*access(avery), day).kits
        ((line,),) = (k.lines for k in kits if k.code == "TRUTH-KIT")
        return line.usable, read_shift(*access(avery), day, "AM", kit).kits.have

    def keep(quantity: str, source: UUID) -> UUID:
        return reserve(
            *access(avery), uuid4(),
            ReserveRequest(
                reserved_at=now(), lot_id=lot, quantity=quantity, source_ref=source,
                expires_at=now(-60),
            ),
        ).result.id  # fmt: skip

    kept = keep("8", booked.session_id)
    assert there() == ("10", 10)
    keep("2", uuid4())
    assert there() == ("8", 8)
    line = dict(
        item_id=bags, lot_id=lot, observed="9", unit_cost=dict(minor=1, currency="INR")
    )
    body = CountRequest.model_validate({"counted_at": now(), "lines": [line]})
    record_count(*access(drew), uuid4(), body, POLICY)
    assert there() == ("7", 7)

    # Three more had come before that count, and their delivery is entered only now.
    # The nine already hold them, so there is still nothing more to promise.
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        columns = ", ".join(
            conn.exec_driver_sql(
                """SELECT column_name FROM information_schema.columns
                   WHERE table_schema = 'public' AND table_name = 'stock_movement'
                     AND is_generated = 'NEVER' AND is_identity = 'NO'"""
            ).scalars()
        )
        conn.exec_driver_sql(
            f"""CREATE TEMP TABLE late ON COMMIT DROP AS
                SELECT {columns} FROM stock_movement WHERE lot_id = '{lot}';
                UPDATE late SET id = gen_random_uuid(), source_ref = gen_random_uuid(),
                    qty_signed = 3,
                    created_at = now() - interval '1 hour';
                INSERT INTO stock_movement ({columns}) SELECT {columns} FROM late"""
        )
    assert there() == ("7", 7)
    # A use from before the count that arrives later was already missing on the shelf.
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            """UPDATE stock_movement SET qty_signed = -1, kind = 'return',
                   event_id = gen_random_uuid()
               WHERE lot_id = %s AND qty_signed = 3""",
            (lot,),
        )
    assert there() == ("7", 7)
    # Neither has a record of its own, so they do not stay in the ledger.
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            "DELETE FROM stock_movement WHERE lot_id = %s AND qty_signed = -1", (lot,)
        )

    # The free units and the reserved ones of a plan come from one moment. Somebody
    # gives the units of this session back between the two questions.
    free = stock_at

    def then_cancel(*given: Any) -> Any:
        found = free(*given)
        cancel_reservation(
            *access(avery), uuid4(), kept, CancelRequest(cancelled_at=now())
        )
        return found

    with patch.object(planning, "stock_at", then_cancel):
        kits = read_plan(*access(avery), day).kits
    assert [k.lines[0].usable for k in kits if k.code == "TRUTH-KIT"] == ["7"]
    assert there() == ("7", 7)
    # Nor does what was set aside for them vanish because it expires in between.
    reserve(
        *access(avery), uuid4(),
        ReserveRequest(
            reserved_at=now(), lot_id=lot, quantity="5", source_ref=booked.session_id,
            expires_at=now(-2 / 60),
        ),
    )  # fmt: skip

    def then_expire(*given: Any) -> Any:
        found = free(*given)
        sleep(2.2)
        return found

    with patch.object(planning, "stock_at", then_expire):
        kits = read_plan(*access(avery), day).kits
    assert [k.lines[0].usable for k in kits if k.code == "TRUTH-KIT"] == ["7"]

    # However often that happens, the answer is never one from in between.
    checks = iter([True] * 7 + [False])
    looks = 0

    def look(*given: Any) -> Any:
        nonlocal looks
        looks += 1
        return free(*given)

    with (
        patch.object(planning, "stock_at", look),
        patch.object(planning, "_expired", lambda *_: next(checks)),
    ):
        read_plan(*access(avery), day)
    assert looks == 8

    # An older count that arrives later hides nothing.
    _, noon = count("late", "2")
    assert noon is not None and stock("late") == ("unknown", None)
    count("late", "10", ago=60)
    assert stock("late") == ("unknown", None)
    # The case of that afternoon is no history of the morning.
    _, morning = count("late", "9", ago=50)
    assert morning is None

    # A complete count takes no further line, whoever asks.
    done, _ = count("order", "10", ago=70)
    with denied("23514"), scoped_transaction(runtime, drew.scope) as conn:
        conn.exec_driver_sql(
            """INSERT INTO count_line (operator_id,site_id,entity_id,snapshot_id,line,
                   item_id,lot_id,expected,observed,actor_id)
               VALUES (%s,%s,%s,%s,2,%s,%s,0,1,%s)""",
            (*OWNER, done, ITEM, LOTS["old"], DREW),
        )

    # Nothing moves or is set aside in the future.
    tomorrow = now(-24 * 60)
    away = dict(lot_id=LOTS["send"], quantity="5", to_site_id=OWNER[1])
    late = SendRequest.model_validate(dict(away, sent_at=tomorrow, to_entity_id=None))
    error = refused(
        "time_in_future", lambda: send_transfer(*access(avery), uuid4(), late)
    )
    assert error.fields == ("sent_at",)
    arrival = ReceiveRequest(received_at=tomorrow, lot_id=LOTS["send"], quantity="5")
    error = refused(
        "time_in_future",
        lambda: receive_transfer(*access(avery), uuid4(), uuid4(), arrival),
    )
    assert error.fields == ("received_at",)
    ahead = CountRequest.model_validate(
        {
            "counted_at": tomorrow,
            "lines": [dict(item_id=ITEM, lot_id=LOTS["send"], observed="1")],
        }
    )
    error = refused(
        "time_in_future", lambda: record_count(*access(drew), uuid4(), ahead, POLICY)
    )
    assert error.fields == ("counted_at",)

    # A hold and a reservation end only with their own event.
    held = hold_lot(
        *access(avery), uuid4(), LOTS["hold"],
        StockHoldRequest(held_at=now(), reason="recall"),
    ).result.id  # fmt: skip
    other = set_aside("order", "1")
    for wrong in (held, other):
        for table, column, key, target in (
            ("stock_hold", "lift_event_id", "event_id", held),
            ("stock_reservation", "cancel_event_id", "id", other),
        ):
            with denied("23514"), scoped_transaction(runtime, PRIMARY) as conn:
                conn.exec_driver_sql(
                    f"UPDATE {table} SET {column}=%s WHERE {key}=%s", (wrong, target)
                )
    assert stock("hold") == ("held", "0")
    lift_hold(*access(avery), uuid4(), held, LiftRequest(lifted_at=now()))
    assert stock("hold") == ("usable", "10")

    # A reservation that expires while it waits for the lot is none.
    with ThreadPoolExecutor(1) as pool:
        with admin.begin() as conn:
            conn.exec_driver_sql(
                "SELECT public.lock_stock_lot(%s,%s,%s,%s)",
                (*OWNER[:2], str(OWNER[2]), LOTS["wait"]),
            )
            slow = pool.submit(set_aside, "wait", "1", 2 / 60)
            deadline = monotonic() + 10
            while not waiting(admin):
                assert monotonic() < deadline, "The expected lock wait never happened"
                sleep(0.02)
            sleep(2.2)
        refused("expires_in_past", lambda: slow.result(10))

    # A held label is on the shelf, but nobody may use it.
    owner_sql(
        "UPDATE serial_unit SET state='HELD', version=version+1 WHERE serial=%s",
        "TRUTH-HELD-0",
    )
    assert stock("held") == ("usable", "1")
    refused("insufficient_stock", lambda: set_aside("held", "2"))

    # Two labels are free, and the count finds one dialyzer. The plan has one, too.
    glass, tray, one, receipt = (uuid4() for _ in range(4))
    catalogue.add_item(PRIMARY, glass, "TRUTH-DZ", "each")
    catalogue.add_conversion(PRIMARY, one, glass, 1, "each", "1")
    catalogue.receive(
        PRIMARY, uuid4(), "supplier", "TRUTH-DZ", uuid4(), glass, one, "2",
        tray, "TRUTH-DZ", date(2099, 1, 1), receipt,
    )  # fmt: skip
    for k in range(2):
        catalogue.issue_label(
            PRIMARY, uuid4(), f"TRUTH-DZ-{k}", "OPERATOR", 1, "WAREHOUSE", tray, receipt
        )
    planned = read_plan(*access(avery), day).dialyzers_ready
    line = dict(
        item_id=glass,
        lot_id=tray,
        observed="1",
        unit_cost=dict(minor=1, currency="INR"),
    )
    body = CountRequest.model_validate({"counted_at": now(), "lines": [line]})
    record_count(*access(drew), uuid4(), body, POLICY)
    assert read_plan(*access(avery), day).dialyzers_ready == planned - 1

    # Two patients are booked, and both dialyzers there belong to one of them.
    pair = date(2098, 3, 4)
    roster = (
        HEADER
        + "".join(
            f"pair-{n},{PRIMARY.site_id},{pair},AM,P-{n},HD,PAYER\n" for n in "ab"
        )
    ).encode()
    digest = sha256(roster).hexdigest()
    commit_roster(*access(avery), uuid4(), roster, digest, pair, now())
    (one_of,) = (
        view.session_id
        for view in read_roster(*access(avery), pair).sessions
        if view.source_booking_id == "pair-a"
    )
    planned = read_plan(*access(avery), pair).dialyzers_ready
    for n in range(2):
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            conn.exec_driver_sql(
                """INSERT INTO serial_unit (operator_id,site_id,entity_id,id,serial,owner,
                       patient_ref,provenance_ref,issued_location,max_uses,actor_id)
                   SELECT operator_id,site_id,entity_id,gen_random_uuid(),%s,'BYO',
                       patient_ref,'form/1','HOME',5,%s
                   FROM care_session WHERE id=%s""",
                (f"TRUTH-OWN-{n}", DREW, one_of),
            )
        assert read_plan(*access(avery), pair).dialyzers_ready == planned + 1
    # Each was used once, and the centre approves no second use.
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            """INSERT INTO serial_use (operator_id,site_id,entity_id,id,event_id,
                   session_id,serial_id,patient_ref,use_no,capture,verification_kind,
                   verified_by,actor_id)
               SELECT operator_id,site_id,entity_id,gen_random_uuid(),
                   gen_random_uuid(),gen_random_uuid(),id,patient_ref,1,'manual','byo_visual',
                   actor_id,actor_id
               FROM serial_unit WHERE serial LIKE 'TRUTH-OWN-%%'"""
        )
    assert read_plan(*access(avery), pair).dialyzers_ready == planned
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            """DELETE FROM serial_use WHERE serial_id IN (
                   SELECT id FROM serial_unit WHERE serial LIKE 'TRUTH-OWN-%%')"""
        )

    # The clock of a tablet runs four minutes ahead. What it sent is gone all the same
    # when somebody counts a minute later, and so is its own count when it is repeated.
    early = SendRequest.model_validate(
        dict(sent_at=now(-4), lot_id=LOTS["soon"], quantity="4", to_site_id=OWNER[1],
             to_entity_id=None)
    )  # fmt: skip
    send_transfer(*access(avery), uuid4(), early)
    line = dict(
        item_id=ITEM, lot_id=LOTS["soon"], observed="6",
        unit_cost=dict(minor=100, currency="INR"),
    )  # fmt: skip
    body = CountRequest.model_validate({"counted_at": now(), "lines": [line]})
    seen = record_count(*access(drew), uuid4(), body, POLICY).result.count.lines[0]
    assert (seen.expected, seen.case_id) == ("6", None), seen
    count("soon", "5", ago=-4)
    count("soon", "6")
    assert stock("soon") == ("usable", "6")

    # A number cannot say which label is gone. Its discard can.
    strict = VariancePolicy(value_threshold_minor=1, currency="INR")
    line = dict(
        item_id=ITEM, lot_id=LOTS["labels"], observed="1",
        unit_cost=dict(minor=100, currency="INR"),
    )  # fmt: skip
    body = CountRequest.model_validate({"counted_at": now(), "lines": [line]})
    found = record_count(*access(drew), uuid4(), body, strict).result.count.lines[0]
    missing = found.case_id
    asked = ask(missing)
    refused("labelled_units_missing", lambda: approve(asked))
    discard(
        *access(avery), uuid4(), "TRUTH-LABELS-1",
        DiscardRequest(discarded_at=now(), reason="lost"),
    )  # fmt: skip
    count("labels", "1")
    assert stock("labels") == ("usable", "1")

    # Whoever covers for the requester by now is not independent any more.
    _, case = count("cover", "1")
    asked = ask(case)
    owner_sql(
        """INSERT INTO assignment (operator_id,id,principal_id,site_id,entity_id,relation,
               model_version,starts_at,expires_at,delegated_from)
           VALUES (%s,%s,%s,%s,%s,'capture','v1',now(),now()+interval '1 day',%s)""",
        OWNER[0], STANDS_IN, BLAIR, *OWNER[1:], COUNTS,
    )  # fmt: skip
    refused("not_independent", lambda: approve(asked))
    owner_sql("UPDATE assignment SET revoked_at=now() WHERE id=%s", STANDS_IN)

    # The count that was made last decides, not the one that arrived last.
    _, newer = count("old", "1")
    _, older = count("old", "3", ago=60)
    refused("superseded", lambda: ask(older))
    listed = {c.case_id for c in read_cases(*access(avery), None, 200).cases}
    assert newer in listed and older not in listed
    with scoped_transaction(runtime, PRIMARY) as conn:
        assert {c.case_id for c in cases_at(conn, now())} == listed
    approve(ask(newer))
    assert stock("old") == ("usable", "1")

    # What was corrected can be taken back, until a newer count speaks for the lot.
    def reversible() -> set[UUID]:
        found = read_adjustments(*access(avery), reversible=True).adjustments
        return {a.case_id for a in found}

    assert newer in reversible()
    count("old", "1")
    assert newer not in reversible()

    # Sixteen were counted, and that was approved. Then a count arrives that was made
    # before the approval and found ten, as many as the books had. Nobody knows which.
    _, more = count("behind", "16", ago=30)
    approve(ask(more))
    assert stock("behind") == ("usable", "16")
    _, none = count("behind", "10", ago=20)
    assert none is None and stock("behind") == ("unknown", None)
    refused("stock_unknown", lambda: set_aside("behind", "1"))
    # The same if the newer count was saved first, as could happen before this rule.
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            """UPDATE count_line SET created_at = now() - interval '1 day'
               WHERE lot_id = %s AND expected = observed""",
            (LOTS["behind"],),
        )
    assert stock("behind") == ("unknown", None)
    count("behind", "16")
    assert stock("behind") == ("usable", "16")

    # A count waits for a correction of the same lot that is being approved.
    _, case = count("race", "11")
    asked = ask(case)
    with admin.connect() as rival, ThreadPoolExecutor(1) as pool:
        rival.exec_driver_sql(
            "SELECT lock_stock_lot(%s,%s,%s,%s)",
            (OWNER[0], OWNER[1], str(OWNER[2] or "site"), LOTS["race"]),
        )
        counting = pool.submit(count, "race", "10")
        sleep(0.5)
        assert not counting.done()
        rival.rollback()
        counting.result()
    refused("superseded", lambda: approve(asked))

    page = read_cases(*access(avery), None, 200)
    assert not {newer, older} & {c.case_id for c in page.cases}
    assert page.open_cases == len(page.cases)
    assert Decimal(stock("order")[1] or 0) == 9
    large(admin)
    print("Verified that only stock that is there is offered, and what corrects it.")
