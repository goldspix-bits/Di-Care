"""Print a label again, and send goods back to their supplier.

The database decides, under the lock of the lot: who may do it, whether the goods are
there, and what happens to a labelled unit.
"""

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.events.service import Receipt
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.sessions.lifecycle import CLOCK_TOLERANCE, Refused
from app.sessions.service import run_command, to_receipt
from app.stock.receiving.service import exact
from app.stock.warehouse.contracts import (
    LabelResult,
    LabelView,
    Refusal,
    Reprint,
    ReprintRequest,
    SupplierReturn,
    SupplierReturnRequest,
    SupplierReturnResult,
    SupplierReturns,
)

SHOWN = 50
# The same duty as receiving: only the warehouse handles labels and suppliers.
ACTION = "stock.receive"
_REFUSED: dict[str, tuple[int, str, Refusal]] = {
    "23505": (409, "already_returned", "after_refresh"),
    "DC020": (409, "insufficient_stock", "after_refresh"),
    "DC024": (422, "unknown_lot", "never"),
    "DC026": (409, "labelled_stock", "never"),
    "DC120": (409, "label_ended", "after_refresh"),
    "DC121": (409, "unit_not_returnable", "after_refresh"),
    "DC122": (422, "label_on_other_lot", "never"),
}
_LABEL = text("""
    SELECT s.id, s.serial, i.code AS item_code, l.lot_code, l.expiry,
           CASE s.state WHEN 'SENT' THEN 'DISCARDED' ELSE s.state END AS state,
           s.state = 'SENT' AS sent_away,
           coalesce(g.source, 'Transfer') AS source,
           coalesce(g.external_ref, t.transfer_id::text) AS external_ref, s.created_at AS labelled_at, s.actor_id AS labelled_by
    FROM public.serial_unit s
    JOIN public.stock_lot l ON (l.operator_id, l.site_id, l.entity_key, l.id)
        = (s.operator_id, s.site_id, s.entity_key, s.lot_id)
    JOIN public.stock_item i ON (i.operator_id, i.site_id, i.entity_key, i.id)
        = (l.operator_id, l.site_id, l.entity_key, l.item_id)
    LEFT JOIN public.transfer_leg t ON (t.operator_id, t.event_id)
        = (s.operator_id, s.transfer_event_id)
    LEFT JOIN public.lot_receipt a ON (a.operator_id, a.site_id, a.entity_key, a.id)
        = (s.operator_id, s.site_id, s.entity_key, s.lot_receipt_id)
    LEFT JOIN public.receipt_line r ON (r.operator_id, r.site_id, r.entity_key, r.id)
        = (a.operator_id, a.site_id, a.entity_key, a.line_id)
    LEFT JOIN public.goods_receipt g ON (g.operator_id, g.site_id, g.entity_key, g.id)
        = (r.operator_id, r.site_id, r.entity_key, r.receipt_id)
    WHERE s.normalized_serial = :serial
    ORDER BY (s.state = 'SENT'), s.created_at DESC LIMIT 1
""")
_REPRINTS = text("""
    SELECT created_at AS printed_at, actor_id AS printed_by, reason,
           count(*) OVER () AS total
    FROM public.label_reprint WHERE serial_id = :serial
    ORDER BY created_at DESC, id LIMIT :shown
""")
_ADD_REPRINT = text("""
    INSERT INTO public.label_reprint
        (operator_id, site_id, entity_id, id, serial_id, reason, actor_id)
    VALUES (:operator, :site, :entity, :id, :serial, :reason, :actor)
""")
_UNITS = text("""
    SELECT normalized_serial, id FROM public.serial_unit
    WHERE normalized_serial = ANY(:serials) AND state <> 'SENT'
""")
_ADD_RETURN = text("""
    INSERT INTO public.supplier_return
        (operator_id, site_id, entity_id, id, lot_id, supplier, external_ref, qty,
         serial_ids, reason, actor_id)
    VALUES (:operator, :site, :entity, :id, :lot, :supplier, :ref, :quantity,
            CAST(:units AS uuid[]), :reason, :actor)
""")
_RETURNS = """
    SELECT r.id AS return_id, r.supplier, r.external_ref, i.code AS item_code,
           i.base_unit, l.lot_code, r.qty, r.reason, r.created_at AS returned_at,
           r.actor_id AS returned_by,
           ARRAY(SELECT s.serial FROM public.serial_unit s
                 WHERE (s.operator_id, s.site_id, s.entity_key)
                       = (r.operator_id, r.site_id, r.entity_key)
                   AND s.id = ANY(r.serial_ids) ORDER BY s.serial) AS serials
    FROM public.supplier_return r
    JOIN public.stock_lot l ON (l.operator_id, l.site_id, l.entity_key, l.id)
        = (r.operator_id, r.site_id, r.entity_key, r.lot_id)
    JOIN public.stock_item i ON (i.operator_id, i.site_id, i.entity_key, i.id)
        = (l.operator_id, l.site_id, l.entity_key, l.item_id)
"""


def _run(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    name: str,
    at: datetime,
    payload: dict[str, Any],
    write: Callable[[Connection, dict[str, Any]], None],
) -> tuple[Receipt, bool]:
    access.read(subject, binding, ACTION)
    scope = binding.scope
    base = dict(
        id=key,
        operator=scope.operator_id,
        site=scope.site_id,
        entity=scope.entity_id,
        actor=scope.principal_id,
    )

    def guarded(conn: Connection) -> None:
        now: datetime = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
        if at > now + CLOCK_TOLERANCE:
            raise Refused(422, "time_in_future")
        try:
            write(conn, base)
        except DBAPIError as exc:
            code = getattr(exc.orig, "sqlstate", None)
            if code == "42501":
                raise PermissionError from exc
            if code in _REFUSED:
                status, refusal, retry = _REFUSED[code]
                raise Refused(status, refusal, retry=retry) from exc
            raise

    return run_command(access, subject, binding, key, name, at, payload, guarded)


def _label(conn: Connection, serial: str) -> tuple[UUID, LabelView]:
    row = conn.execute(_LABEL, {"serial": serial}).mappings().one_or_none()
    if row is None:
        raise Refused(404, "not_found")
    found = dict(row)
    unit = found.pop("id")
    prints = conn.execute(_REPRINTS, {"serial": unit, "shown": SHOWN}).all()
    return unit, LabelView(
        **found,
        reprints=tuple(
            Reprint(printed_at=p.printed_at, printed_by=p.printed_by, reason=p.reason)
            for p in prints
        ),
        reprint_count=prints[0].total if prints else 0,
    )


def read_label(
    access: Access, subject: str, binding: Binding, serial: str
) -> LabelView:
    access.read(subject, binding, ACTION)
    with scoped_transaction(access.engine, binding.scope) as conn:
        return _label(conn, serial)[1]


def reprint(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    serial: str,
    request: ReprintRequest,
) -> tuple[LabelResult, bool]:
    def write(conn: Connection, base: dict[str, Any]) -> None:
        unit, _ = _label(conn, serial)
        conn.execute(_ADD_REPRINT, dict(base, serial=unit, reason=request.reason))

    receipt, created = _run(
        access, subject, binding, key, "stock.label_reprinted", request.printed_at,
        {"serial": serial, **request.model_dump(mode="json")}, write,
    )  # fmt: skip
    with scoped_transaction(access.engine, binding.scope) as conn:
        _, label = _label(conn, serial)
    return LabelResult(receipt=to_receipt(receipt), label=label), created


def _view(row: Any) -> SupplierReturn:
    found = dict(row)
    quantity = exact(found.pop("qty"))
    return SupplierReturn(
        **{**found, "serials": tuple(found["serials"])}, quantity=quantity
    )


def return_goods(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    request: SupplierReturnRequest,
) -> tuple[SupplierReturnResult, bool]:
    def write(conn: Connection, base: dict[str, Any]) -> None:
        units = {
            row.normalized_serial: row.id
            for row in conn.execute(_UNITS, {"serials": list(request.serials)})
        }
        for n, serial in enumerate(request.serials):
            if serial not in units:
                raise Refused(422, "unknown_label", (f"serials.{n}",))
        conn.execute(
            _ADD_RETURN,
            dict(
                base,
                lot=request.lot_id,
                supplier=request.supplier,
                ref=request.external_ref,
                quantity=Decimal(request.quantity or len(units)),
                # In one order, so that two returns cannot deadlock.
                units=sorted(units.values()),
                reason=request.reason,
            ),
        )

    receipt, created = _run(
        access, subject, binding, key, "stock.goods_returned", request.returned_at,
        request.model_dump(mode="json"), write,
    )  # fmt: skip
    with scoped_transaction(access.engine, binding.scope) as conn:
        row = conn.execute(text(_RETURNS + " WHERE r.id = :id"), {"id": key})
        saved = _view(row.mappings().one())
    return SupplierReturnResult(
        receipt=to_receipt(receipt), supplier_return=saved
    ), created


def read_returns(access: Access, subject: str, binding: Binding) -> SupplierReturns:
    access.read(subject, binding, "stock.receipt.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        rows = conn.execute(
            text(_RETURNS + " ORDER BY r.created_at DESC, r.id LIMIT :shown"),
            {"shown": SHOWN + 1},
        ).mappings()
        found = [_view(row) for row in rows]
    return SupplierReturns(returns=tuple(found[:SHOWN]), more=len(found) > SHOWN)
