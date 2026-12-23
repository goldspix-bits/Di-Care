"""Exercise usable stock, reservations, holds and transfers under real grants."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from time import monotonic, sleep
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import scoped_transaction
from app.sessions.lifecycle import Refused
from app.stock.availability.contracts import (
    CancelRequest,
    LiftRequest,
    LotStock,
    ReceiveRequest,
    ReserveRequest,
    SendRequest,
    StockHoldRequest,
)
from app.stock.availability.service import (
    cancel_reservation,
    hold_lot,
    lift_hold,
    read_availability,
    read_transfers,
    receive_transfer,
    reserve,
    send_transfer,
)
from app.stock.catalogue.service import Catalogue
from tools.ci.services.identity import COVER, PRIMARY, SECOND, SITE_ONLY, denied

NOW = datetime.now(UTC)
FAR = date(2099, 1, 1)
# Each item has one lot: the quantity received and its expiry.
RECEIVED: dict[str, tuple[str, date | None]] = {
    "plain": ("10", FAR), "last": ("1", FAR), "all": ("10", date(2020, 1, 1)),
    "soon": ("10", NOW.date() + timedelta(days=3)), "nodate": ("10", None),
    "timed": ("10", FAR), "counted": ("10", FAR), "moved": ("10", FAR),
    "labelled": ("3", FAR), "held": ("10", FAR),
}  # fmt: skip
ITEMS = {name: UUID(int=70_000 + n) for n, name in enumerate(RECEIVED)}
LOTS = {name: UUID(int=71_000 + n) for n, name in enumerate(RECEIVED)}
THERE = UUID(int=73_001)
WRONG = UUID(int=73_002)
EMPTY = UUID(int=70_900)


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def seed(admin: Engine, runtime: Engine) -> None:
    with admin.begin() as conn:
        conn.exec_driver_sql("""
            GRANT SELECT, INSERT, UPDATE (cancel_event_id)
                ON public.stock_reservation TO scope_reader;
            GRANT SELECT, INSERT, UPDATE (lift_event_id)
                ON public.stock_hold TO scope_reader;
            GRANT SELECT, INSERT ON public.transfer_leg TO scope_reader;
            GRANT SELECT ON public.lot_availability TO scope_reader;
        """)
        # Only a warehouse assignment labels units.
        conn.exec_driver_sql(
            """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,'warehouse','v1',
                now()-interval '1 hour',now()+interval '1 day')""",
            (
                PRIMARY.operator_id, UUID(int=70_990), PRIMARY.principal_id,
                PRIMARY.site_id, PRIMARY.entity_id,
            ),
        )  # fmt: skip
    catalogue = Catalogue(runtime)

    def add(scope: object, base: int, item: UUID, code: str, lot: UUID, quantity: str,
            expiry: date | None) -> None:  # fmt: skip
        catalogue.add_item(scope, item, code, "each")  # type: ignore[arg-type]
        catalogue.add_conversion(scope, UUID(int=base), item, 1, "each", "1")  # type: ignore[arg-type]
        catalogue.receive(
            scope, UUID(int=base + 1), "supplier", f"AVAIL-{base}", UUID(int=base + 2),  # type: ignore[arg-type]
            item, UUID(int=base), quantity, lot, code, expiry, UUID(int=base + 3),
        )  # fmt: skip

    for n, (name, (quantity, expiry)) in enumerate(RECEIVED.items()):
        add(PRIMARY, 72_000 + n * 10, ITEMS[name], f"AVAIL-{name}", LOTS[name],
            quantity, expiry)  # fmt: skip
    # The same product at the other scope, and another one.
    add(SITE_ONLY, 74_000, UUID(int=74_100), "AVAIL-moved", THERE, "1", FAR)
    add(SITE_ONLY, 74_010, UUID(int=74_101), "AVAIL-other", WRONG, "1", FAR)
    catalogue.add_item(PRIMARY, EMPTY, "AVAIL-empty", "each")


def verify(admin: Engine, runtime: Engine) -> None:
    seed(admin, runtime)
    primary, cover, abroad, site_only = (
        Binding(subject=str(s.principal_id), role="capture", scope=s)
        for s in (PRIMARY, COVER, SECOND, SITE_ONLY)
    )
    access = Access(runtime, "demo", (primary, cover, abroad, site_only), FixedRoles())

    def stock(name: str, day: date | None = None) -> LotStock:
        found = read_availability(access, primary.subject, primary, day)
        (item,) = (i for i in found.items if i.item_id == ITEMS[name])
        (lot,) = item.lots
        assert item.usable == lot.usable
        return lot

    def there() -> str | None:
        found = read_availability(access, site_only.subject, site_only, None)
        return next(
            lot.usable for i in found.items for lot in i.lots if lot.lot_id == THERE
        )

    def book(name: str, quantity: str, minutes: float = 60, by: Binding = primary,
             source: UUID | None = None, key: UUID | None = None) -> UUID:  # fmt: skip
        return reserve(
            access, by.subject, by, key or uuid4(),
            ReserveRequest(
                reserved_at=NOW, lot_id=LOTS[name], quantity=quantity,
                source_ref=source or uuid4(),
                expires_at=datetime.now(UTC) + timedelta(minutes=minutes),
            ),
        ).result.id  # fmt: skip

    def cancel(booking: UUID, by: Binding = primary) -> object:
        return cancel_reservation(
            access, by.subject, by, uuid4(), booking, CancelRequest(cancelled_at=NOW)
        )

    def hold(name: str) -> UUID:
        return hold_lot(
            access, primary.subject, primary, uuid4(), LOTS[name],
            StockHoldRequest(held_at=NOW, reason="recall"),
        ).result.id  # fmt: skip

    def lift(hold_id: UUID, by: Binding = primary) -> object:
        return lift_hold(
            access, by.subject, by, uuid4(), hold_id, LiftRequest(lifted_at=NOW)
        )

    def send(name: str, quantity: str, entity: UUID | None = None) -> UUID:
        return send_transfer(
            access, primary.subject, primary, uuid4(),
            SendRequest(
                sent_at=NOW, lot_id=LOTS[name], quantity=quantity,
                to_site_id=PRIMARY.site_id, to_entity_id=entity,
            ),
        ).result.id  # fmt: skip

    def receive(transfer: UUID, quantity: str, lot: UUID = THERE,
                by: Binding = site_only) -> object:  # fmt: skip
        return receive_transfer(
            access, by.subject, by, uuid4(), transfer,
            ReceiveRequest(received_at=NOW, lot_id=lot, quantity=quantity),
        )  # fmt: skip

    def owner_sql(sql: str, *params: object) -> None:
        with admin.begin() as conn:
            conn.exec_driver_sql(sql, params)

    # Known, expired, and not known.
    assert (stock("plain").status, stock("plain").usable) == ("usable", "10")
    assert (stock("all").status, stock("all").usable) == ("expired", "0")
    assert (stock("nodate").status, stock("nodate").usable) == ("unknown", None)
    assert stock("soon").usable == "10"
    assert stock("soon", NOW.date() + timedelta(days=9)).status == "expired"
    items = read_availability(access, primary.subject, primary, None).items
    (empty,) = (i for i in items if i.item_id == EMPTY)
    assert (empty.usable, empty.lots) == (None, ())

    # A reservation counts once, whoever repeats it, and ends when it expires.
    key, source = uuid4(), uuid4()
    first = book("plain", "4", key=key, source=source)
    lot = stock("plain")
    assert (lot.on_hand, lot.reserved, lot.usable) == ("10", "4", "6")
    refused("already_reserved", lambda: book("plain", "1", source=source))
    refused("insufficient_stock", lambda: book("plain", "7"))
    refused("insufficient_stock", lambda: book("plain", "6.000001"))
    book("plain", "6", by=cover)
    assert stock("plain").usable == "0"
    cancel(first)
    refused("already_cancelled", lambda: cancel(first))
    refused("not_found", lambda: cancel(uuid4()))
    refused("not_found", lambda: cancel(first, abroad))
    assert stock("plain").usable == "4"
    refused("expires_in_past", lambda: book("timed", "1", minutes=-1))
    book("timed", "10")
    owner_sql(
        "ALTER TABLE stock_reservation DISABLE TRIGGER USER;"
        " UPDATE stock_reservation SET expires_at = clock_timestamp()"
        f" WHERE lot_id = '{LOTS['timed']}';"
        " ALTER TABLE stock_reservation ENABLE TRIGGER USER"
    )
    assert (stock("timed").reserved, stock("timed").usable) == ("0", "10")
    for name, code in (("nodate", "stock_unknown"), ("all", "lot_expired")):
        refused(code, lambda n=name: book(n, "1"))  # type: ignore[misc]
    refused(
        "unknown_lot",
        lambda: reserve(
            access, abroad.subject, abroad, uuid4(),
            ReserveRequest(
                reserved_at=NOW, lot_id=LOTS["plain"], quantity="1",
                source_ref=uuid4(), expires_at=NOW + timedelta(hours=1),
            ),
        ),
    )  # fmt: skip

    # Two people want the last unit. One gets it.
    with ThreadPoolExecutor(4) as pool:
        tries = [
            pool.submit(book, "last", "1", by=by)
            for by in (primary, cover, primary, cover)
        ]
    errors = [t.exception() for t in tries]
    assert [e.code for e in errors if isinstance(e, Refused)] == [
        "insufficient_stock"
    ] * 3 and errors.count(None) == 1
    assert (stock("last").reserved, stock("last").usable) == ("1", "0")

    # Held and reserved stock is excluded once, and the hold is lifted once.
    book("held", "4")
    one, two = hold("held"), hold("held")
    assert (stock("held").status, stock("held").usable) == ("held", "0")
    refused("lot_held", lambda: book("held", "1"))
    refused("lot_held", lambda: send("held", "1"))
    refused("not_found", lambda: lift(one, abroad))
    lift(one)
    refused("already_lifted", lambda: lift(one))
    assert stock("held").status == "held"
    lift(two)
    assert (stock("held").status, stock("held").usable) == ("usable", "6")
    hold("all")
    assert (stock("all").status, stock("all").usable) == ("expired", "0")

    # A difference in the last count leaves the balance unknown.
    counted = LOTS["counted"]
    count_again(admin, counted, ITEMS["counted"], "8")
    assert (stock("counted").status, stock("counted").usable) == ("unknown", None)
    refused("stock_unknown", lambda: book("counted", "1"))

    # Until the next count agrees.
    count_again(admin, counted, ITEMS["counted"], "10")
    assert (stock("counted").status, stock("counted").usable) == ("usable", "10")

    # What a session used is not taken off a second time, and what it no longer
    # needs is free again.
    for state, used, reserved in (
        ("draft", False, "3"),
        ("started", False, "3"),
        ("started", True, "0"),
        ("cancelled", False, "0"),
        ("missed", False, "0"),
    ):
        session = add_session(admin, state, used)
        booking = book("counted", "3", source=session)
        lot = stock("counted")
        assert (lot.reserved, lot.on_hand) == (reserved, "10"), (state, used)
        cancel(booking)

    # A reservation that waits behind a hold sees it.
    with ThreadPoolExecutor(2) as pool:
        with admin.begin() as conn:
            conn.exec_driver_sql(
                "SELECT lock_stock_lot(%s,%s,%s,%s)",
                (PRIMARY.operator_id, PRIMARY.site_id, str(PRIMARY.entity_id), counted),
            )
            ahead = pool.submit(hold, "counted")
            until(admin, 1)
            behind = pool.submit(book, "counted", "1")
            until(admin, 2)
        ahead.result(10)
        refused("lot_held", lambda: behind.result(10))

    # Goods on the way are usable at neither end, and arrive once.
    book("moved", "2")
    refused("insufficient_stock", lambda: send("moved", "9"))
    refused("same_place", lambda: send("moved", "1", PRIMARY.entity_id))
    refused("unknown_destination", lambda: send("moved", "1", uuid4()))
    moving = send("moved", "5")
    assert (stock("moved").on_hand, stock("moved").usable) == ("5", "3")
    assert there() == "1"
    refused("not_found", lambda: receive(moving, "5", LOTS["moved"], primary))
    refused("not_found", lambda: receive(moving, "5", by=abroad))
    refused("wrong_lot", lambda: receive(moving, "5", WRONG))
    refused("unknown_lot", lambda: receive(moving, "5", LOTS["moved"]))
    refused("more_than_sent", lambda: receive(moving, "6"))
    for by in (primary, site_only):
        (shown,) = read_transfers(access, by.subject, by).transfers
        assert (shown.transfer_id, shown.sent, shown.received) == (moving, "5", None)
    assert read_transfers(access, abroad.subject, abroad).transfers == ()
    receive(moving, "4")
    refused("already_received", lambda: receive(moving, "1"))
    assert there() == "5" and stock("moved").on_hand == "5"
    (shown,) = read_transfers(access, primary.subject, primary).transfers
    assert (shown.sent, shown.received, shown.missing) == ("5", "4", "1")

    # Labelled units do not travel without their label.
    allocation = UUID(int=72_003 + list(RECEIVED).index("labelled") * 10)
    for n in range(2):
        Catalogue(runtime).issue_label(
            PRIMARY, uuid4(), f"AVAIL-S{n}", "OPERATOR", 5, "WAREHOUSE",
            LOTS["labelled"], allocation,
        )  # fmt: skip
    refused("labelled_stock", lambda: send("labelled", "2"))
    send("labelled", "1")
    assert stock("labelled").on_hand == "2"

    # The database keeps the rules without the service.
    with denied("DC020"), scoped_transaction(runtime, PRIMARY) as conn:
        conn.exec_driver_sql(
            """INSERT INTO stock_reservation (operator_id,site_id,entity_id,id,lot_id,
               source_ref,qty,expires_at,actor_id) SELECT operator_id,site_id,entity_id,
               id,%s,%s,1,now()+interval '1 hour',actor_id FROM stock_reservation
               WHERE id=%s""",
            (LOTS["last"], uuid4(), first),
        )
    for sql in (
        "UPDATE stock_reservation SET qty=1",
        "UPDATE stock_hold SET reason='x'",
        "UPDATE transfer_leg SET qty=1",
        "DELETE FROM transfer_leg",
        "DELETE FROM stock_hold",
        "DELETE FROM stock_reservation",
    ):
        with denied("42501"), scoped_transaction(runtime, PRIMARY) as conn:
            conn.exec_driver_sql(sql)
        code = "55000" if "transfer_leg" in sql else "23514"
        with denied(code), admin.begin() as conn:
            conn.exec_driver_sql(sql)
    with denied("23514"), scoped_transaction(runtime, PRIMARY) as conn:
        conn.exec_driver_sql(
            """INSERT INTO stock_movement (operator_id,site_id,entity_id,event_id,line,
               kind,lot_id,qty_signed,source_ref,actor_id)
               SELECT operator_id,site_id,entity_id,event_id,2,'transfer_in',lot_id,9,
               transfer_id,actor_id FROM transfer_leg WHERE transfer_id=%s
               AND kind='out'""",
            (moving,),
        )
    for table, closing, opened in (
        ("stock_reservation", "cancel_event_id", "id"),
        ("stock_hold", "lift_event_id", "event_id"),
    ):
        with denied("23514"), admin.begin() as conn:
            conn.exec_driver_sql(
                f"UPDATE {table} SET {closing} = {opened} WHERE {closing} IS NOT NULL"
            )
    # Every leg matches one movement, so the ledger and the transfers agree.
    with admin.connect() as conn:
        assert not conn.exec_driver_sql("""
            SELECT * FROM transfer_leg l FULL JOIN (
                SELECT * FROM stock_movement WHERE kind LIKE 'transfer%%') m
              ON (m.operator_id, m.event_id, m.lot_id) = (l.operator_id, l.event_id, l.lot_id)
             AND m.qty_signed = CASE l.kind WHEN 'in' THEN l.qty ELSE -l.qty END
            WHERE l.event_id IS NULL OR m.event_id IS NULL""").all()
    forget(admin, counted)
    print("Verified usable stock, reservations, holds and transfers on PostgreSQL.")


def until(admin: Engine, expected: int) -> None:
    deadline = monotonic() + 10
    while monotonic() < deadline:
        with admin.connect() as conn:
            waiting: int = conn.exec_driver_sql(
                """SELECT count(*) FROM pg_stat_activity
                   WHERE datname = current_database() AND wait_event_type = 'Lock'"""
            ).scalar_one()
            if waiting >= expected:
                return
        sleep(0.02)
    raise AssertionError("The expected lock wait never happened")


# The proofs for counts and uses cover how these rows come about. They have no
# parents here, so `forget` removes them before anybody restores a backup.
WHERE = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)


def count_again(admin: Engine, lot: UUID, item: UUID, observed: str) -> None:
    line = uuid4()
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            """INSERT INTO count_line (operator_id,site_id,entity_id,id,snapshot_id,line,
               item_id,lot_id,expected,observed,actor_id)
               VALUES (%s,%s,%s,%s,%s,1,%s,%s,10,%s,%s)""",
            (*WHERE, line, uuid4(), item, lot, observed, PRIMARY.principal_id),
        )
        if observed != "10":
            conn.exec_driver_sql(
                """INSERT INTO variance_case (operator_id,site_id,entity_id,line_id,
                   item_id,business_date,delta,owner,due_at,actor_id)
                   VALUES (%s,%s,%s,%s,%s,'2026-01-01',-2,%s,now(),%s)""",
                (*WHERE, line, item, PRIMARY.principal_id, PRIMARY.principal_id),
            )


def forget(admin: Engine, lot: UUID) -> None:
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        for sql in (
            """DELETE FROM variance_case WHERE line_id IN
               (SELECT id FROM count_line WHERE lot_id = %s)""",
            "DELETE FROM count_line WHERE lot_id = %s",
            """WITH gone AS (DELETE FROM care_session WHERE id IN
                   (SELECT source_ref FROM stock_reservation WHERE lot_id = %s)
                   RETURNING id)
               DELETE FROM serial_use WHERE session_id IN (SELECT id FROM gone)""",
        ):
            assert conn.exec_driver_sql(sql, (lot,)).rowcount > 0


def add_session(admin: Engine, state: str, used: bool) -> UUID:
    session, person = uuid4(), PRIMARY.principal_id
    station = uuid4() if state == "started" else None
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            """INSERT INTO care_session (operator_id,site_id,entity_id,id,booking_id,
               patient_ref,batch_id,line,station_id,loop_version,state,actor_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,1,%s,%s,%s,%s)""",
            (*WHERE, session, uuid4(), uuid4(), uuid4(), station,
             1 if station else None, state, person),
        )  # fmt: skip
        if used:
            conn.exec_driver_sql(
                """INSERT INTO serial_use (operator_id,site_id,entity_id,session_id,
                   serial_id,use_no,patient_ref,capture,verification_kind,verified_by,
                   event_id,actor_id)
                   VALUES (%s,%s,%s,%s,%s,1,%s,'barcode','operator_lot',%s,%s,%s)""",
                (*WHERE, session, uuid4(), uuid4(), person, uuid4(), person),
            )
    return session
