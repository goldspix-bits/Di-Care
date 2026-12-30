"""Send goods to another place, receive them there, and settle what never arrived.

The database moves the stock and the labels with each step, under the lock of the lot.
"""

from decimal import Decimal
from typing import Any
from uuid import UUID, uuid5

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.sessions.lifecycle import Refused
from app.stock.availability.service import Done, exact, refusals, run_stock
from app.stock.shipments.contracts import (
    ArrivalRequest,
    Goods,
    Place,
    SettlementRequest,
    Shipment,
    ShipmentBoard,
    ShipmentRequest,
)

ACTION = "stock.transfer"
SHOWN = 200
_REFUSED = {
    "DC131": (409, "label_not_on_way"),
    "DC132": (409, "unit_not_sendable"),
}
_LOT = """
    SELECT l.id AS lot, i.code, i.base_unit, l.lot_code, l.expiry
    FROM public.stock_lot l JOIN public.stock_item i
      ON (i.operator_id, i.site_id, i.entity_key, i.id)
         = (l.operator_id, l.site_id, l.entity_key, l.item_id)
"""
_LEG = text("""
    INSERT INTO public.transfer_leg
        (operator_id, site_id, entity_id, transfer_id, lot_id, kind, qty, event_id,
         other_site_id, other_entity_id, item_code, base_unit, lot_code, expiry,
         serials, reason, actor_id)
    VALUES (:operator, :site, :entity, :transfer, :lot, :kind, :quantity, :event,
            :other_site, :other_entity, :code, :base_unit, :lot_code, :expiry,
            CAST(:serials AS text[]), :reason, :actor)
""")
_SENT = text("""
    SELECT site_id, entity_id, other_site_id, other_entity_id, lot_id AS lot,
           item_code AS code, base_unit, lot_code, expiry
    FROM public.transfer_leg WHERE transfer_id = :transfer AND kind = 'out'
""")
_ADD_ITEM = text("""
    INSERT INTO public.stock_item
        (operator_id, site_id, entity_id, id, code, base_unit, actor_id)
    VALUES (:operator, :site, :entity, :id, :code, :base_unit, :actor)
    ON CONFLICT DO NOTHING
""")
_ADD_UNIT = text("""
    INSERT INTO public.unit_conversion
        (operator_id, site_id, entity_key, id, item_id, revision, from_unit, factor,
         actor_id)
    VALUES (:operator, :site, coalesce(CAST(:entity AS text), 'site'), :id, :item, 1,
            :base_unit, 1, :actor)
""")
_ITEM = text("SELECT id, base_unit FROM public.stock_item WHERE code = :code")
_ADD_LOT = text("""
    INSERT INTO public.stock_lot
        (operator_id, site_id, entity_key, id, item_id, lot_code, expiry, actor_id)
    VALUES (:operator, :site, coalesce(CAST(:entity AS text), 'site'), :id, :item,
            :lot_code, :expiry, :actor)
    ON CONFLICT (operator_id, site_id, entity_key, item_id, lot_code) DO NOTHING
""")
_KNOWN_LOT = text("""
    SELECT id, expiry FROM public.stock_lot
    WHERE item_id = :item AND lot_code = :lot_code
""")
_BOARD = text("""
    SELECT o.transfer_id, o.item_code, o.base_unit, o.lot_code, o.expiry,
           o.created_at AS sent_at, o.qty AS sent, x.received, o.qty - x.done AS open,
           ARRAY(SELECT s FROM unnest(o.serials) s
                 WHERE NOT EXISTS (
                     SELECT FROM public.transfer_leg l
                     WHERE (l.operator_id, l.transfer_id) = (o.operator_id, o.transfer_id)
                       AND l.kind <> 'out' AND s = ANY(l.serials))
                 ORDER BY s) AS open_serials,
           (o.site_id, o.entity_key) = (:site, :scope) AS mine,
           o.site_id, o.entity_id, o.other_site_id, o.other_entity_id
    FROM public.transfer_leg o
    CROSS JOIN LATERAL (
        SELECT coalesce(sum(l.qty), 0) AS done,
               sum(l.qty) FILTER (WHERE l.kind = 'in') AS received
        FROM public.transfer_leg l
        WHERE (l.operator_id, l.transfer_id) = (o.operator_id, o.transfer_id)
          AND l.kind <> 'out'
    ) x
    WHERE o.kind = 'out' AND x.done < o.qty
    ORDER BY o.created_at, o.transfer_id LIMIT :shown
""")


def _leg(
    conn: Connection,
    base: dict[str, Any],
    kind: str,
    transfer: UUID,
    lot: Any,
    other: tuple[UUID, UUID | None],
    goods: Goods,
    reason: str | None = None,
) -> None:
    values = dict(
        base, kind=kind, transfer=transfer, lot=lot["lot"], code=lot["code"],
        base_unit=lot["base_unit"], lot_code=lot["lot_code"], expiry=lot["expiry"],
        quantity=Decimal(goods.quantity or len(goods.serials)),
        # In one order, so that two commands cannot deadlock.
        serials=sorted(goods.serials), reason=reason, other_site=other[0],
        other_entity=other[1],
    )  # fmt: skip
    try:
        with refusals("already_received"):
            conn.execute(_LEG, values)
    except DBAPIError as exc:
        code = getattr(exc.orig, "sqlstate", None) or ""
        if code in _REFUSED:
            raise Refused(*_REFUSED[code], ("serials",)) from exc
        if code == "23503" and kind == "out":
            raise Refused(422, "unknown_destination", ("to_site_id",)) from exc
        raise


def send(
    access: Access, subject: str, binding: Binding, key: UUID, request: ShipmentRequest
) -> Done:
    other = (request.to_site_id, request.to_entity_id)

    def write(conn: Connection, base: dict[str, Any]) -> None:
        if other == (binding.scope.site_id, binding.scope.entity_id):
            raise Refused(422, "same_place", ("to_site_id", "to_entity_id"))
        found = conn.execute(text(_LOT + " WHERE l.id = :id"), {"id": request.lot_id})
        lot = found.mappings().one_or_none()
        if lot is None:
            raise Refused(422, "unknown_lot", ("lot_id",))
        _leg(conn, base, "out", key, lot, other, request)

    return run_stock(
        access, subject, binding, key, ACTION, "stock.shipped", "sent_at", request.sent_at,
        request.model_dump(mode="json"), write,
    )  # fmt: skip


def _sent(conn: Connection, transfer_id: UUID) -> Any:
    found = conn.execute(_SENT, {"transfer": transfer_id}).mappings().one_or_none()
    if found is None:
        raise Refused(404, "not_found")
    return found


def _own_lot(conn: Connection, base: dict[str, Any], sent: Any) -> dict[str, Any]:
    """The lot of the same goods here. Its first arrival sets it up."""
    values = dict(base, **sent)
    item_id = uuid5(base["event"], "item")
    if conn.execute(_ADD_ITEM, dict(values, id=item_id)).rowcount:
        unit = dict(values, id=uuid5(base["event"], "unit"), item=item_id)
        conn.execute(_ADD_UNIT, unit)
    item = conn.execute(_ITEM, values).one()
    if item.base_unit != sent["base_unit"]:
        raise Refused(409, "item_differs")
    values.update(item=item.id, id=uuid5(base["event"], "lot"))
    conn.execute(_ADD_LOT, values)
    lot = conn.execute(_KNOWN_LOT, values).one()
    if lot.expiry != sent["expiry"]:
        raise Refused(409, "lot_expiry_differs")
    return dict(sent, lot=lot.id)


def receive(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    transfer_id: UUID,
    request: ArrivalRequest,
) -> Done:
    here = (binding.scope.site_id, binding.scope.entity_id)

    def write(conn: Connection, base: dict[str, Any]) -> None:
        sent = _sent(conn, transfer_id)
        if (sent["other_site_id"], sent["other_entity_id"]) != here:
            raise Refused(404, "not_found")
        origin = (sent["site_id"], sent["entity_id"])
        lot = _own_lot(conn, base, sent)
        _leg(conn, base, "in", transfer_id, lot, origin, request)

    return run_stock(
        access, subject, binding, key, ACTION, "stock.shipment_received",
        "received_at", request.received_at,
        {"transfer_id": str(transfer_id), **request.model_dump(mode="json")},
        write, transfer_id,
    )  # fmt: skip


def settle(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    transfer_id: UUID,
    request: SettlementRequest,
) -> Done:
    """Only the sender answers for goods that did not arrive."""
    here = (binding.scope.site_id, binding.scope.entity_id)

    def write(conn: Connection, base: dict[str, Any]) -> None:
        sent = _sent(conn, transfer_id)
        if (sent["site_id"], sent["entity_id"]) != here:
            raise Refused(404, "not_found")
        other = (sent["other_site_id"], sent["other_entity_id"])
        _leg(
            conn, base, request.outcome, transfer_id, sent, other, request,
            request.reason,
        )  # fmt: skip

    return run_stock(
        access, subject, binding, key, ACTION, "stock.shipment_settled",
        "settled_at", request.settled_at,
        {"transfer_id": str(transfer_id), **request.model_dump(mode="json")},
        write, transfer_id,
    )  # fmt: skip


def read_board(access: Access, subject: str, binding: Binding) -> ShipmentBoard:
    access.read(subject, binding, "stock.read")
    scope = binding.scope
    here = (scope.site_id, scope.entity_id)
    with scoped_transaction(access.engine, scope) as conn:
        places = {
            (row.site_id, row.entity_id): Place(**row._mapping)
            for row in conn.execute(text("SELECT * FROM public.transfer_places()"))
        }
        rows = conn.execute(
            _BOARD,
            dict(site=scope.site_id, scope=str(here[1] or "site"), shown=SHOWN),
        ).all()
    return ShipmentBoard(
        shipments=tuple(
            Shipment(
                transfer_id=row.transfer_id,
                direction="sent" if row.mine else "incoming",
                other=places[
                    (row.other_site_id, row.other_entity_id)
                    if row.mine
                    else (row.site_id, row.entity_id)
                ],
                item_code=row.item_code,
                base_unit=row.base_unit,
                lot_code=row.lot_code,
                expiry=row.expiry,
                sent_at=row.sent_at,
                sent=exact(row.sent),
                received=None if row.received is None else exact(row.received),
                open=exact(row.open),
                open_serials=tuple(row.open_serials),
            )
            for row in rows
        ),
        places=tuple(place for key, place in places.items() if key != here),
    )
