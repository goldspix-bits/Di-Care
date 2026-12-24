"""Record goods as they arrive, and label each unit that is used by its serial.

One delivery is one command: every line, lot, label and stock movement of it is
saved, or none. The database posts the movement of each lot itself.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid5

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.events.service import JsonValue
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.sessions.contracts import CommandReceipt
from app.sessions.lifecycle import CLOCK_TOLERANCE, Refused
from app.sessions.service import run_command
from app.stock.catalogue.service import CatalogueRejected, convert
from app.stock.receiving.contracts import (
    AddItemRequest,
    GoodsReceipt,
    ItemList,
    ReceiptLine,
    ReceiptList,
    ReceivedLine,
    ReceiveGoodsRequest,
    ReceivingResult,
    StockItem,
    Unit,
    whole,
)

# The database raises this for an item whose reuse is approved.
SINGLE_USE = 1
SHOWN = 50
RESERVED = "opening count"

_ITEMS = text("""
    SELECT i.id AS item_id, i.code, i.base_unit,
           c.id AS conversion_id, c.from_unit, c.factor
    FROM public.stock_item i
    LEFT JOIN LATERAL (
        SELECT DISTINCT ON (u.from_unit) u.id, u.from_unit, u.factor
        FROM public.unit_conversion u
        WHERE (u.operator_id, u.site_id, u.entity_key, u.item_id)
            = (i.operator_id, i.site_id, i.entity_key, i.id)
        ORDER BY u.from_unit, u.revision DESC
    ) c ON true
    ORDER BY i.code, i.id, c.factor, c.from_unit
""")
_NOW = text("SELECT clock_timestamp()")
_ADD_ITEM = text("""
    INSERT INTO public.stock_item
        (operator_id, site_id, entity_id, id, code, base_unit, actor_id)
    VALUES (:operator, :site, :entity, :id, :code, :unit, :actor)
""")
_ADD_UNIT = text("""
    INSERT INTO public.unit_conversion
        (operator_id, site_id, entity_key, id, item_id, revision, from_unit, factor,
         actor_id)
    VALUES (:operator, :site, :scope, :id, :item, 1, :unit, :factor, :actor)
""")
_ADD_RECEIPT = text("""
    INSERT INTO public.goods_receipt
        (operator_id, site_id, entity_id, id, source, external_ref, actor_id)
    VALUES (:operator, :site, :entity, :id, :source, :ref, :actor)
""")
_FACTOR = text("""
    SELECT factor FROM public.unit_conversion WHERE id = :conversion AND item_id = :item
""")
_ADD_LINE = text("""
    INSERT INTO public.receipt_line
        (operator_id, site_id, entity_key, id, receipt_id, line, item_id,
         conversion_id, input_qty, base_qty, actor_id)
    VALUES (:operator, :site, :scope, :id, :receipt, :line, :item, :conversion,
            :quantity, :base, :actor)
""")
_ADD_LOT = text("""
    INSERT INTO public.stock_lot
        (operator_id, site_id, entity_key, id, item_id, lot_code, expiry, actor_id)
    VALUES (:operator, :site, :scope, :id, :item, :code, :expiry, :actor)
    ON CONFLICT (operator_id, site_id, entity_key, item_id, lot_code) DO NOTHING
""")
_LOT = text("""
    SELECT id, expiry FROM public.stock_lot WHERE item_id = :item AND lot_code = :code
""")
_ADD_ALLOCATION = text("""
    INSERT INTO public.lot_receipt
        (operator_id, site_id, entity_key, id, line_id, item_id, lot_id, qty, actor_id)
    VALUES (:operator, :site, :scope, :id, :line, :item, :lot, :base, :actor)
""")
_ADD_LABEL = text("""
    INSERT INTO public.serial_unit
        (operator_id, site_id, entity_id, id, serial, lot_id, lot_receipt_id, owner,
         issued_location, max_uses, actor_id)
    VALUES (:operator, :site, :entity, :id, :serial, :lot, :allocation, 'OPERATOR',
            'WAREHOUSE', :uses, :actor)
""")
_RECEIPTS = text("""
    SELECT id, source, external_ref, created_at, actor_id FROM public.goods_receipt
    ORDER BY created_at DESC, id LIMIT :shown
""")
_LINES = text("""
    SELECT l.receipt_id, l.line, i.code AS item_code, l.input_qty, c.from_unit,
           a.qty, i.base_unit, b.lot_code, b.expiry,
           (SELECT count(*) FROM public.serial_unit s
            WHERE (s.operator_id, s.site_id, s.entity_key, s.lot_receipt_id)
                = (a.operator_id, a.site_id, a.entity_key, a.id)) AS labels
    FROM public.receipt_line l
    JOIN public.stock_item i ON (i.operator_id, i.site_id, i.entity_key, i.id)
        = (l.operator_id, l.site_id, l.entity_key, l.item_id)
    JOIN public.unit_conversion c ON (c.operator_id, c.site_id, c.entity_key, c.id)
        = (l.operator_id, l.site_id, l.entity_key, l.conversion_id)
    JOIN public.lot_receipt a ON (a.operator_id, a.site_id, a.entity_key, a.line_id)
        = (l.operator_id, l.site_id, l.entity_key, l.id)
    JOIN public.stock_lot b ON (b.operator_id, b.site_id, b.entity_key, b.id)
        = (a.operator_id, a.site_id, a.entity_key, a.lot_id)
    WHERE l.receipt_id = ANY(:receipts)
    ORDER BY l.receipt_id, l.line, b.lot_code
""")


@dataclass(frozen=True)
class Done:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: ReceivingResult
    created: bool


@contextmanager
def _unique(code: str, fields: tuple[str, ...]) -> Iterator[None]:
    try:
        yield
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise Refused(409, code, fields) from exc
        raise


def exact(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _run(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    action: str,
    name: str,
    at: datetime,
    payload: dict[str, JsonValue],
    write: Callable[[Connection, dict[str, Any]], None],
) -> Done:
    access.read(subject, binding, action)
    scope = binding.scope
    base = dict(
        operator=scope.operator_id,
        site=scope.site_id,
        entity=scope.entity_id,
        scope=str(scope.entity_id) if scope.entity_id else "site",
        actor=scope.principal_id,
    )

    def apply(conn: Connection) -> None:
        now: datetime = conn.execute(_NOW).scalar_one()
        if at > now + CLOCK_TOLERANCE:
            raise Refused(422, "time_in_future")
        write(conn, base)

    receipt, created = run_command(
        access, subject, binding, key, name, at, payload, apply
    )
    return Done(
        ReceivingResult(
            receipt=CommandReceipt(
                event_id=receipt.event_id, accepted_at=receipt.accepted_at
            ),
            id=receipt.event_id,
        ),
        created,
    )


def read_items(access: Access, subject: str, binding: Binding) -> ItemList:
    access.read(subject, binding, "stock.read")
    found: dict[UUID, StockItem] = {}
    with scoped_transaction(access.engine, binding.scope) as conn:
        for row in conn.execute(_ITEMS):
            item = found.get(row.item_id) or StockItem(
                item_id=row.item_id, code=row.code, base_unit=row.base_unit, units=()
            )
            if row.conversion_id is not None:
                unit = Unit(
                    conversion_id=row.conversion_id,
                    name=row.from_unit,
                    factor=exact(row.factor),
                )
                item = item.model_copy(update={"units": (*item.units, unit)})
            found[row.item_id] = item
    return ItemList(items=tuple(found.values()))


def add_item(
    access: Access, subject: str, binding: Binding, key: UUID, request: AddItemRequest
) -> Done:
    def write(conn: Connection, base: dict[str, Any]) -> None:
        with _unique("item_exists", ("code",)):
            conn.execute(
                _ADD_ITEM,
                dict(base, id=key, code=request.code, unit=request.base_unit),
            )
        units = [(request.base_unit, Decimal(1))]
        units += [(pack.name, Decimal(pack.factor)) for pack in request.packs]
        for n, (name, factor) in enumerate(units):
            conn.execute(
                _ADD_UNIT,
                dict(
                    base, id=uuid5(key, f"unit-{n}"), item=key, unit=name, factor=factor
                ),
            )

    return _run(
        access, subject, binding, key, "stock.item.add", "stock.item_added",
        request.added_at, request.model_dump(mode="json"), write,
    )  # fmt: skip


def _receive_line(
    conn: Connection, base: dict[str, Any], key: UUID, n: int, line: ReceivedLine
) -> None:
    def where(name: str) -> tuple[str, ...]:
        return (f"lines.{n - 1}.{name}",)

    factor = conn.scalar(
        _FACTOR, dict(conversion=line.conversion_id, item=line.item_id)
    )
    if factor is None:
        raise Refused(422, "unknown_unit", where("conversion_id"))
    try:
        quantity = convert(line.quantity, factor)
    except CatalogueRejected as exc:
        raise Refused(422, "quantity_not_exact", where("quantity")) from exc
    if line.serials and not (whole(quantity) and quantity == len(line.serials)):
        raise Refused(422, "label_count_differs", where("serials"))
    line_id, allocation = uuid5(key, f"line-{n}"), uuid5(key, f"allocation-{n}")
    values = dict(base, item=line.item_id, code=line.lot_code, expiry=line.expiry)
    conn.execute(
        _ADD_LINE,
        dict(
            values, id=line_id, receipt=key, line=n, conversion=line.conversion_id,
            quantity=Decimal(line.quantity), base=quantity,
        ),
    )  # fmt: skip
    # A second delivery of a known lot adds to it.
    conn.execute(_ADD_LOT, dict(values, id=uuid5(key, f"lot-{n}")))
    lot = conn.execute(_LOT, values).one()
    if lot.expiry != line.expiry:
        raise Refused(409, "lot_expiry_differs", where("expiry"))
    conn.execute(
        _ADD_ALLOCATION,
        dict(values, id=allocation, line=line_id, lot=lot.id, base=quantity),
    )
    # In one order, so that two deliveries with the same labels cannot deadlock.
    with _unique("label_in_use", where("serials")):
        for serial in sorted(line.serials):
            conn.execute(
                _ADD_LABEL,
                dict(
                    base, id=uuid5(key, f"serial-{serial}"), serial=serial, lot=lot.id,
                    allocation=allocation, uses=SINGLE_USE,
                ),
            )  # fmt: skip


def post_receipt(
    conn: Connection,
    base: dict[str, Any],
    key: UUID,
    source: str,
    reference: str,
    lines: tuple[ReceivedLine, ...],
) -> None:
    """Save one receipt with its lots, labels and movements."""
    with _unique("already_received", ("external_ref",)):
        conn.execute(_ADD_RECEIPT, dict(base, id=key, source=source, ref=reference))
    for n, line in enumerate(lines, 1):
        _receive_line(conn, base, key, n, line)


def receive_goods(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    request: ReceiveGoodsRequest,
) -> Done:
    def write(conn: Connection, base: dict[str, Any]) -> None:
        # Only a signed count may use this name. The database refuses it as well.
        if request.source.lower() == RESERVED:
            raise Refused(422, "source_reserved", ("source",))
        post_receipt(
            conn, base, key, request.source, request.external_ref, request.lines
        )

    return _run(
        access, subject, binding, key, "stock.receive", "stock.goods_received",
        request.received_at, request.model_dump(mode="json"), write,
    )  # fmt: skip


def read_receipts(access: Access, subject: str, binding: Binding) -> ReceiptList:
    access.read(subject, binding, "stock.receipt.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        heads = conn.execute(_RECEIPTS, {"shown": SHOWN + 1}).all()
        lines: dict[UUID, list[ReceiptLine]] = {}
        wanted = {"receipts": [head.id for head in heads[:SHOWN]]}
        for row in conn.execute(_LINES, wanted):
            lines.setdefault(row.receipt_id, []).append(
                ReceiptLine(
                    line=row.line,
                    item_code=row.item_code,
                    quantity=exact(row.input_qty),
                    unit=row.from_unit,
                    base_quantity=exact(row.qty),
                    base_unit=row.base_unit,
                    lot_code=row.lot_code,
                    expiry=row.expiry,
                    labels=row.labels,
                )
            )
    return ReceiptList(
        receipts=tuple(
            GoodsReceipt(
                receipt_id=head.id,
                source=head.source,
                external_ref=head.external_ref,
                recorded_at=head.created_at,
                recorded_by=head.actor_id,
                lines=tuple(lines.get(head.id, ())),
            )
            for head in heads[:SHOWN]
        ),
        more=len(heads) > SHOWN,
    )
