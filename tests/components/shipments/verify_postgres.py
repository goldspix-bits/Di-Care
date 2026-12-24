"""Send labelled units and loose goods, receive them short, and settle the rest."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.lifecycle import Refused
from app.stock.availability.service import read_availability
from app.stock.issue.service import read_serial
from app.stock.receiving.contracts import (
    AddItemRequest,
    ReceivedLine,
    ReceiveGoodsRequest,
)
from app.stock.receiving.service import add_item, read_items, receive_goods
from app.stock.shipments.contracts import (
    ArrivalRequest,
    SettlementRequest,
    Shipment,
    ShipmentRequest,
)
from app.stock.shipments.service import read_board, receive, send, settle
from app.stock.warehouse.service import read_label
from tools.ci.services.identity import PRIMARY, SITE, denied

GRANTS = """
    GRANT EXECUTE ON FUNCTION public.transfer_places() TO scope_reader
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
    run = uuid4().hex[:6].upper()
    operator, person = PRIMARY.operator_id, PRIMARY.principal_id
    depot, ward = uuid4(), uuid4()

    def binding(entity: UUID, role: str) -> Binding:
        scope = Scope(operator, person, SITE, entity, uuid4())
        return Binding(subject=str(person), role=role, scope=scope)

    stores, nurse = binding(depot, "warehouse"), binding(ward, "capture")
    clerk = binding(depot, "manager")
    with admin.begin() as conn:
        conn.exec_driver_sql(GRANTS)
        for entity, name in ((depot, "depot"), (ward, "ward")):
            conn.exec_driver_sql(
                "INSERT INTO billing_entity VALUES (%s,%s,%s)",
                (operator, entity, f"{name}-{run}"),
            )
            conn.exec_driver_sql(
                "INSERT INTO site_entity VALUES (%s,%s,%s)", (operator, SITE, entity)
            )
        for held in (stores, nurse, clerk):
            scope = held.scope
            conn.exec_driver_sql(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (
                    operator, scope.assignment_id, person, SITE, scope.entity_id,
                    held.role,
                ),
            )  # fmt: skip
    access = Access(runtime, "demo", (stores, nurse, clerk), FixedRoles())
    who = (access, stores.subject, stores)

    def now() -> datetime:
        return datetime.now(UTC)

    def deliver(kind: str, quantity: int, labels: tuple[str, ...] = ()) -> UUID:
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

    def on_hand(by: Binding, kind: str) -> str | None:
        for item in read_availability(access, by.subject, by, None).items:
            if item.code == f"{kind}-{run}" and item.lots:
                return item.lots[0].on_hand
        return None

    def ship(lot: UUID, to: UUID = ward, by: Binding = stores, **goods: Any) -> UUID:
        request = ShipmentRequest(
            sent_at=now(), lot_id=lot, to_site_id=SITE, to_entity_id=to, **goods
        )
        return send(access, by.subject, by, uuid4(), request).result.id

    def arrive(transfer: UUID, by: Binding = nurse, **goods: Any) -> None:
        request = ArrivalRequest(received_at=now(), **goods)
        receive(access, by.subject, by, uuid4(), transfer, request)

    def close(
        transfer: UUID, outcome: Literal["back", "lost"], by: Binding = stores,
        **goods: Any,
    ) -> None:  # fmt: skip
        request = SettlementRequest(
            settled_at=now(), outcome=outcome, reason="counted_again", **goods
        )
        settle(access, by.subject, by, uuid4(), transfer, request)

    def board(by: Binding = stores) -> dict[UUID, Shipment]:
        found = read_board(access, by.subject, by).shipments
        return {s.transfer_id: s for s in found}

    one, two, three, four = (f"{run}-{n}" for n in range(4))
    units = deliver("DZ", 4, (one, two, three, four))
    loose = deliver("SALINE", 10)

    # Labelled units go by their label, to a known place, from the depot's own lot.
    refused("labelled_stock", lambda: ship(units, quantity="1"))
    refused("unit_not_sendable", lambda: ship(loose, serials=(one,)))
    refused("same_place", lambda: ship(units, to=depot, serials=(one,)))
    refused("unknown_destination", lambda: ship(units, to=uuid4(), serials=(one,)))
    with denied():
        ship(units, by=clerk, serials=(one,))
    names = {p.name for p in read_board(*who).places}
    assert any(f"ward-{run}" in name for name in names)
    assert not any(f"depot-{run}" in name for name in names)

    moved = ship(units, serials=(three, one, two))
    assert on_hand(stores, "DZ") == "1"
    assert read_serial(*who, one).detail == "SENT"
    refused("unit_not_sendable", lambda: ship(units, serials=(one,)))
    seen = board(nurse)[moved]
    assert (seen.direction, seen.open, seen.open_serials) == (
        "incoming", "3", (one, two, three),
    )  # fmt: skip
    assert f"depot-{run}" in seen.other.name

    # The ward sets up nothing. The first arrival brings the item and the lot along.
    refused("labelled_stock", lambda: arrive(moved, quantity="2"))
    refused("label_not_on_way", lambda: arrive(moved, serials=(four,)))
    refused("not_found", lambda: arrive(moved, by=stores, serials=(one,)))
    assert on_hand(nurse, "DZ") is None
    arrive(moved, serials=(two, one))
    assert on_hand(nurse, "DZ") == "2"
    here = read_serial(access, nurse.subject, nurse, one)
    assert (here.state, here.uses, here.lot_code) == ("AVAILABLE", 0, f"LOT-DZ-{run}")
    assert read_label(*who, one).state == "SENT"
    refused("already_received", lambda: arrive(moved, serials=(three,)))
    assert board()[moved].open_serials == (three,)

    # The third unit was still in the depot. It gets its label back there.
    with denied():
        close(moved, "back", by=clerk, serials=(three,))
    refused("not_found", lambda: close(moved, "lost", by=nurse, serials=(three,)))
    refused("label_not_on_way", lambda: close(moved, "back", serials=(four,)))
    close(moved, "back", serials=(three,))
    assert moved not in board() and moved not in board(nurse)
    assert (on_hand(stores, "DZ"), read_serial(*who, three).state) == ("2", "AVAILABLE")
    again = ship(units, serials=(three,))
    arrive(again, serials=(three,))
    assert on_hand(nurse, "DZ") == "3"

    # Loose goods: short, partly found again, and the rest given up.
    crate = ship(loose, quantity="6")
    arrive(crate, quantity="3")
    refused("more_than_sent", lambda: close(crate, "lost", quantity="4"))
    close(crate, "back", quantity="1")
    assert (on_hand(stores, "SALINE"), board()[crate].open) == ("5", "2")
    close(crate, "lost", quantity="2")
    assert on_hand(stores, "SALINE") == "5" and crate not in board()
    refused("more_than_sent", lambda: close(crate, "back", quantity="1"))

    # The receiver takes it while the sender takes it back. Only one of them has it.
    raced = ship(units, serials=(four,))

    def attempt(call: Callable[[], None]) -> str:
        try:
            call()
        except Refused as error:
            return error.code
        return "done"

    with ThreadPoolExecutor(2) as pool:
        outcomes = sorted(pool.map(attempt, (
            lambda: arrive(raced, serials=(four,)),
            lambda: close(raced, "back", serials=(four,)),
        )))  # fmt: skip
    assert outcomes == ["done", "more_than_sent"], outcomes
    with admin.connect() as conn:
        live, total = conn.exec_driver_sql(
            """SELECT count(*) FILTER (WHERE state <> 'SENT'), count(*)
               FROM serial_unit WHERE serial = %s""",
            (four,),
        ).one()
    assert (live, total) == (1, 2)

    # No label appears at a place without its arrival.
    with denied("23514"), admin.begin() as conn:
        conn.exec_driver_sql(
            """INSERT INTO serial_unit (operator_id, site_id, entity_id, id, serial,
                   lot_id, transfer_event_id, owner, issued_location, max_uses, actor_id)
               SELECT operator_id, site_id, entity_id, gen_random_uuid(), 'FORGED-1',
                   lot_id, event_id, 'OPERATOR', 'WAREHOUSE', 1, actor_id
               FROM transfer_leg WHERE event_id = %s""",
            (moved,),
        )
    print("Verified labelled units and loose goods between places, short and settled.")
