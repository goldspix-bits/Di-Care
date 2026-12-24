"""Receive goods and label them under real grants."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.lifecycle import Refused
from app.stock.availability.service import read_availability
from app.stock.receiving.contracts import (
    AddItemRequest,
    PackUnit,
    ReceivedLine,
    ReceiveGoodsRequest,
)
from app.stock.receiving.service import (
    Done,
    add_item,
    read_items,
    read_receipts,
    receive_goods,
)
from tools.ci.services.identity import PRIMARY, SECOND, SITE_ONLY, denied

FAR = date(2099, 1, 1)
GRANTS = """
    GRANT SELECT, INSERT ON public.stock_item, public.unit_conversion,
        public.goods_receipt, public.receipt_line, public.stock_lot,
        public.lot_receipt, public.serial_unit TO scope_reader;
    GRANT SELECT ON public.lot_availability TO scope_reader;
"""


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def warehouse(scope: Scope, number: int) -> Binding:
    """The same person and place, under a warehouse assignment."""
    held = Scope(
        scope.operator_id, scope.principal_id, scope.site_id, scope.entity_id,
        UUID(int=number),
    )  # fmt: skip
    return Binding(subject=str(scope.principal_id), role="warehouse", scope=held)


def verify(admin: Engine, runtime: Engine) -> None:
    stores, abroad, next_door = (
        warehouse(scope, 75_001 + n)
        for n, scope in enumerate((PRIMARY, SECOND, SITE_ONLY))
    )
    with admin.begin() as conn:
        conn.exec_driver_sql(GRANTS)
        for binding in (stores, abroad, next_door):
            scope = binding.scope
            conn.exec_driver_sql(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,'warehouse','v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (
                    scope.operator_id, scope.assignment_id, scope.principal_id,
                    scope.site_id, scope.entity_id,
                ),
            )  # fmt: skip
    nurse = Binding(subject=str(PRIMARY.principal_id), role="capture", scope=PRIMARY)
    access = Access(runtime, "demo", (stores, abroad, next_door, nurse), FixedRoles())
    code = f"RECEIVE-{uuid4().hex[:8]}".upper()

    def count(table: str, where: str = "true") -> int:
        with admin.connect() as conn:
            sql = f"SELECT count(*) FROM public.{table} WHERE {where}"
            return int(conn.exec_driver_sql(sql).scalar_one())

    def item(name: str, by: Binding = stores, key: UUID | None = None) -> Done:
        return add_item(
            access, by.subject, by, key or uuid4(),
            AddItemRequest(
                added_at=datetime.now(UTC), code=name, base_unit="each",
                packs=(PackUnit(name="carton", factor="12"),),
            ),
        )  # fmt: skip

    made = item(code).result.id
    refused("item_exists", lambda: item(code))
    with denied():
        item(f"{code}-nurse", nurse)
    # The same code in another operator is another item.
    item(code, abroad)
    (known,) = (
        i for i in read_items(access, nurse.subject, nurse).items if i.item_id == made
    )
    units = {unit.name: unit for unit in known.units}
    assert {n: u.factor for n, u in units.items()} == {"each": "1", "carton": "12"}

    def line(quantity: str = "1", unit: str = "each", **more: Any) -> ReceivedLine:
        fields: dict[str, Any] = {
            "item_id": made, "conversion_id": units[unit].conversion_id,
            "quantity": quantity, "lot_code": "L1", "expiry": FAR, **more,
        }  # fmt: skip
        return ReceivedLine(**fields)

    def receive(
        ref: str, *lines: ReceivedLine, by: Binding = stores, key: UUID | None = None,
        minutes: float = 0,
    ) -> Done:  # fmt: skip
        return receive_goods(
            access, by.subject, by, key or uuid4(),
            ReceiveGoodsRequest(
                received_at=NOW + timedelta(minutes=minutes), source="Supplier A",
                external_ref=f"{code}-{ref}", lines=lines,
            ),
        )  # fmt: skip

    def on_hand(lot: str) -> str | None:
        stock = read_availability(access, nurse.subject, nurse, None)
        (found,) = (i for i in stock.items if i.item_id == made)
        return next((x.on_hand for x in found.lots if x.lot_code == lot), None)

    NOW = datetime.now(UTC)
    # Two lots, one of them labelled. A repeat adds nothing.
    key = uuid4()
    labels = (f"{code}-A", f"{code}-B")
    goods = (line("2", "carton"), line("2", lot_code="L2", serials=labels))
    first = receive("1", *goods, key=key)
    again = receive("1", *goods, key=key)
    assert (first.created, again.created) == (True, False)
    assert first.result == again.result
    assert (on_hand("L1"), on_hand("L2")) == ("24", "2")
    where = f"serial LIKE '{code}%%'"
    assert count("serial_unit", f"{where} AND max_uses = 1") == 2

    # Whatever is refused leaves nothing behind.
    tables = (
        "goods_receipt", "receipt_line", "stock_lot", "lot_receipt", "serial_unit",
        "stock_movement", "command_receipt",
    )  # fmt: skip
    before = [count(table) for table in tables]
    refused("already_received", lambda: receive("1", line()))
    refused("command_conflict", lambda: receive("1", line(), key=key))
    refused("lot_expiry_differs", lambda: receive("2", line(expiry=date(2098, 1, 1))))
    refused("lot_expiry_differs", lambda: receive("2", line(expiry=None)))
    refused("label_in_use", lambda: receive("2", line(), line(serials=labels[:1])))
    refused("label_count_differs", lambda: receive("2", line("2", serials=("X9",))))
    refused("label_count_differs", lambda: receive("2", line("0.5", serials=("X9",))))
    refused(
        "quantity_not_exact", lambda: receive("2", line("99999999999999", "carton"))
    )
    refused("unknown_unit", lambda: receive("2", line(item_id=uuid4())))
    refused("unknown_unit", lambda: receive("2", line(), by=next_door))
    refused("unknown_unit", lambda: receive("2", line(), by=abroad))
    refused("time_in_future", lambda: receive("2", line(), minutes=30))
    with denied():
        receive("2", line(), by=nurse)
    assert [count(table) for table in tables] == before

    # A later delivery adds to a known lot.
    receive("3", line("6"))
    assert on_hand("L1") == "30"

    # Two people receive one delivery note, and two notes bring one new lot.
    def attempt(job: tuple[str, ReceivedLine]) -> str:
        try:
            receive(*job)
        except Refused as error:
            return error.code
        return "saved"

    with ThreadPoolExecutor(2) as pool:
        same = [("4", line()), ("4", line())]
        assert sorted(pool.map(attempt, same)) == ["already_received", "saved"]
        new = [(ref, line(lot_code="L3")) for ref in ("5", "6")]
        assert list(pool.map(attempt, new)) == ["saved", "saved"]
    assert (on_hand("L1"), on_hand("L3")) == ("31", "2")

    listed = read_receipts(access, stores.subject, stores).receipts
    head = next(r for r in listed if r.receipt_id == key)
    assert head.recorded_by == PRIMARY.principal_id
    assert [
        (x.line, x.quantity, x.unit, x.base_quantity, x.lot_code, x.labels)
        for x in head.lines
    ] == [(1, "2", "carton", "24", "L1", 0), (2, "2", "each", "2", "L2", 2)]
    assert key not in {
        r.receipt_id for r in read_receipts(access, abroad.subject, abroad).receipts
    }
    with denied():
        read_receipts(access, nurse.subject, nurse)
    print("Verified deliveries, labels, repeats, races and isolation on PostgreSQL.")
