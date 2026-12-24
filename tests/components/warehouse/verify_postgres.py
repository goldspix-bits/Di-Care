"""Print labels again and send goods back, with every refusal and a race."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.lifecycle import Refused
from app.stock.availability.contracts import ReserveRequest, StockHoldRequest
from app.stock.availability.service import hold_lot, read_availability, reserve
from app.stock.receiving.contracts import (
    AddItemRequest,
    ReceivedLine,
    ReceiveGoodsRequest,
)
from app.stock.receiving.service import add_item, read_items, receive_goods
from app.stock.reuse.contracts import DiscardRequest
from app.stock.reuse.service import discard
from app.stock.warehouse.contracts import (
    LabelView,
    ReprintRequest,
    SupplierReturnRequest,
    SupplierReturnResult,
)
from app.stock.warehouse.service import (
    read_label,
    read_returns,
    reprint,
    return_goods,
)
from tools.ci.services.identity import PRIMARY, denied

GRANTS = """
    GRANT SELECT, INSERT ON public.label_reprint, public.supplier_return TO scope_reader
"""
FAR = date(2099, 1, 1)


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def verify(admin: Engine, runtime: Engine) -> None:
    stores, nurse, manager = (
        Binding(
            subject=str(PRIMARY.principal_id), role=role,
            scope=Scope(
                PRIMARY.operator_id, PRIMARY.principal_id, PRIMARY.site_id,
                PRIMARY.entity_id, uuid4(),
            ),
        )
        for role in ("warehouse", "capture", "manager")
    )  # fmt: skip
    with admin.begin() as conn:
        conn.exec_driver_sql(GRANTS)
        for held in (stores, nurse, manager):
            scope = held.scope
            conn.exec_driver_sql(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (
                    scope.operator_id, scope.assignment_id, scope.principal_id,
                    scope.site_id, scope.entity_id, held.role,
                ),
            )  # fmt: skip
    access = Access(runtime, "demo", (stores, nurse, manager), FixedRoles())
    who = (access, stores.subject, stores)
    run = uuid4().hex[:6].upper()

    def now() -> datetime:
        return datetime.now(UTC)

    def receive(kind: str, quantity: int, labels: tuple[str, ...] = ()) -> UUID:
        """One delivery of a new item. Its lot comes back."""
        code = f"{kind}-{run}"
        made = add_item(
            *who, uuid4(), AddItemRequest(added_at=now(), code=code, base_unit="each")
        ).result.id  # fmt: skip
        (unit,) = (
            u for i in read_items(*who).items if i.item_id == made for u in i.units
        )
        line = ReceivedLine(
            item_id=made, conversion_id=unit.conversion_id, quantity=str(quantity),
            lot_code=f"LOT-{code}", expiry=FAR, serials=labels,
        )  # fmt: skip
        receive_goods(
            *who, uuid4(),
            ReceiveGoodsRequest(
                received_at=now(), source="Maker", external_ref=code, lines=(line,)
            ),
        )  # fmt: skip
        (found,) = (i for i in read_availability(*who, None).items if i.item_id == made)
        return found.lots[0].lot_id

    def on_hand(lot: UUID) -> str | None:
        (found,) = (
            x for i in read_availability(*who, None).items for x in i.lots
            if x.lot_id == lot
        )  # fmt: skip
        return found.on_hand

    def back(
        lot: UUID, note: str, by: Binding = stores, key: UUID | None = None, **what: Any
    ) -> tuple[SupplierReturnResult, bool]:
        request = SupplierReturnRequest(
            returned_at=what.pop("at", None) or now(), supplier="Maker",
            external_ref=note, lot_id=lot, reason="recalled", **what,
        )  # fmt: skip
        return return_goods(access, by.subject, by, key or uuid4(), request)

    def again(serial: str, by: Binding = stores, key: UUID | None = None) -> LabelView:
        request = ReprintRequest(printed_at=now(), reason="torn")
        return reprint(access, by.subject, by, key or uuid4(), serial, request)[0].label

    one, two, three, four = (f"{run}-{n}" for n in range(4))
    loose = receive("SALINE", 10)
    dialyzers = receive("DZL", 4, (one, two, three, four))

    # Only the warehouse. The database asks for the same role as the service.
    for wrong in (nurse, manager):
        with denied():
            again(one, by=wrong)
        with denied():
            back(loose, "RMA-0", by=wrong, quantity="1")
    with admin.connect() as conn:
        assert conn.exec_driver_sql(
            "SELECT count(*) FROM supplier_return"
        ).scalar_one() == 0  # fmt: skip

    # A label keeps its serial, its origin and every print.
    assert read_label(*who, one).reprints == ()
    refused("not_found", lambda: read_label(*who, "NOBODY-1"))
    again(one)
    seen = again(one)
    assert (seen.serial, seen.external_ref, seen.reprint_count) == (
        one, f"DZL-{run}", 2,
    )  # fmt: skip
    assert {p.reason for p in seen.reprints} == {"torn"}

    # Goods without labels go back by quantity, and never more than is free.
    key, at = uuid4(), now()
    for created in (True, False):
        saved, fresh = back(loose, "RMA-1", key=key, at=at, quantity="4")
        assert fresh is created and saved.supplier_return.quantity == "4"
    assert on_hand(loose) == "6"
    refused("already_returned", lambda: back(loose, "RMA-1", quantity="1"))
    reserve(
        access, nurse.subject, nurse, uuid4(),
        ReserveRequest(
            reserved_at=now(), lot_id=loose, quantity="5", source_ref=uuid4(),
            expires_at=now() + timedelta(hours=1),
        ),
    )  # fmt: skip
    refused("insufficient_stock", lambda: back(loose, "RMA-2", quantity="2"))
    refused("unknown_lot", lambda: back(uuid4(), "RMA-2", quantity="1"))

    # Labelled units go back one by one, also from a lot that is held.
    refused("labelled_stock", lambda: back(dialyzers, "RMA-3", quantity="1"))
    refused("unknown_label", lambda: back(dialyzers, "RMA-3", serials=("NOBODY-1",)))
    refused("label_on_other_lot", lambda: back(loose, "RMA-3", serials=(one,)))
    hold_lot(access, nurse.subject, nurse, uuid4(), dialyzers,
        StockHoldRequest(held_at=now(), reason="recall"),
    )  # fmt: skip
    returned, _ = back(dialyzers, "RMA-3", serials=(two, one))
    assert returned.supplier_return.serials == (one, two)
    assert (on_hand(dialyzers), read_label(*who, one).state) == ("2", "RETURNED")
    refused("label_ended", lambda: again(one))
    refused("unit_not_returnable", lambda: back(dialyzers, "RMA-4", serials=(one,)))
    gone = DiscardRequest(discarded_at=now(), reason="suspect")
    refused(
        "already_discarded",
        lambda: discard(access, nurse.subject, nurse, uuid4(), one, gone),
    )
    discard(access, nurse.subject, nurse, uuid4(), three, gone)
    refused("unit_not_returnable", lambda: back(dialyzers, "RMA-4", serials=(three,)))

    # Two notes take the same unit at once. It leaves one time.
    def attempt(note: str) -> str:
        try:
            back(dialyzers, note, serials=(four,))
        except Refused as error:
            return error.code
        return "done"

    with ThreadPoolExecutor(2) as pool:
        outcomes = sorted(pool.map(attempt, ("RMA-5", "RMA-6")))
    assert outcomes[0] == "done" and outcomes[1] in (
        "insufficient_stock", "unit_not_returnable",
    ), outcomes  # fmt: skip
    assert on_hand(dialyzers) == "0"
    assert {r.external_ref for r in read_returns(*who).returns} > {"RMA-1", "RMA-3"}

    # Nothing is edited, and no unit is marked as returned without a return.
    for table in ("label_reprint", "supplier_return"):
        with admin.connect() as conn, denied("55000"):
            conn.exec_driver_sql(f"DELETE FROM {table}")
    other = f"{run}-X"
    receive("DZX", 1, (other,))
    with denied("55000"), admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE serial_unit SET state='RETURNED', version=version+1 WHERE serial=%s",
            (other,),
        )
    print("Verified labels printed again, goods sent back and what may not go back.")
