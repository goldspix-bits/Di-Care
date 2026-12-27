"""Say which stock is usable, and set it aside, hold it or move it.

The database decides. It locks the lot and refuses more than is usable, so two
people never get the same unit.
"""

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, TextClause, text
from sqlalchemy.exc import DBAPIError

from app.events.service import JsonValue
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.sessions.contracts import CommandReceipt
from app.sessions.lifecycle import Refused, require_time
from app.sessions.service import run_command
from app.stock.availability.contracts import (
    Availability,
    CancelRequest,
    ItemStock,
    LiftRequest,
    LotStock,
    ReceiveRequest,
    ReserveRequest,
    SendRequest,
    StockHoldRequest,
    StockResult,
    Transfer,
    TransferList,
)

_CODES = {
    "DC020": (409, "insufficient_stock"),
    "DC021": (409, "stock_unknown"),
    "DC022": (409, "lot_held"),
    "DC023": (409, "lot_expired"),
    "DC024": (422, "unknown_lot"),
    "DC025": (422, "expires_in_past"),
    "DC026": (409, "labelled_stock"),
    "DC027": (404, "not_found"),
    "DC028": (422, "more_than_sent"),
    "DC029": (422, "wrong_lot"),
    # Labelled units arrive by their label, through the shipments.
    "DC130": (409, "labelled_stock"),
}
_NOW = text("""
    SELECT clock_timestamp() AS now,
           (clock_timestamp() AT TIME ZONE timezone)::date AS today
    FROM public.site WHERE id = :site
""")
# Each lot is worked out once, and not again for each item.
_STOCK = text("""
    WITH lots AS MATERIALIZED (SELECT * FROM public.lot_availability)
    SELECT i.id AS item_id, i.code, i.base_unit, a.lot_id, a.lot_code, a.expiry,
           a.status, a.on_hand, a.reserved, a.usable
    FROM public.stock_item i
    LEFT JOIN lots a
      ON (a.operator_id, a.site_id, a.entity_key, a.item_id)
         = (i.operator_id, i.site_id, i.entity_key, i.id)
    ORDER BY i.code, i.id, a.expiry NULLS LAST, a.lot_code
""")
_LOT = text("""
    SELECT i.code, i.base_unit, l.lot_code, l.expiry
    FROM public.stock_lot l JOIN public.stock_item i
      ON (i.operator_id, i.site_id, i.entity_key, i.id)
         = (l.operator_id, l.site_id, l.entity_key, l.item_id)
    WHERE l.id = :lot
""")
_RESERVE = text("""
    INSERT INTO public.stock_reservation
        (operator_id, site_id, entity_id, id, lot_id, source_ref, qty, expires_at,
         actor_id)
    VALUES (:operator, :site, :entity, :event, :lot, :source, :quantity, :expires,
            :actor)
""")
_HOLD = text("""
    INSERT INTO public.stock_hold
        (operator_id, site_id, entity_id, event_id, lot_id, reason, actor_id)
    VALUES (:operator, :site, :entity, :event, :lot, :reason, :actor)
""")
_LEG = text("""
    INSERT INTO public.transfer_leg
        (operator_id, site_id, entity_id, transfer_id, lot_id, kind, qty, event_id,
         other_site_id, other_entity_id, item_code, base_unit, lot_code, expiry,
         actor_id)
    VALUES (:operator, :site, :entity, :transfer, :lot, :kind, :quantity, :event,
            :other_site, :other_entity, :code, :base_unit, :lot_code, :expiry, :actor)
""")
_SENT = text("""
    SELECT site_id, entity_id FROM public.transfer_leg
    WHERE transfer_id = :transfer AND kind = 'out' AND other_site_id = :site
      AND other_entity_id IS NOT DISTINCT FROM CAST(:entity AS uuid)
""")
_TRANSFERS = text("""
    SELECT o.transfer_id, o.item_code, o.base_unit, o.lot_code, o.expiry,
           o.created_at AS sent_at, o.qty AS sent, i.qty AS received,
           o.qty - i.qty - s.qty AS missing,
           CASE WHEN o.site_id = :site
                 AND o.entity_id IS NOT DISTINCT FROM CAST(:entity AS uuid)
                THEN 'sent' ELSE 'incoming' END AS direction
    FROM public.transfer_leg o
    LEFT JOIN public.transfer_leg i
      ON (i.operator_id, i.transfer_id, i.kind) = (o.operator_id, o.transfer_id, 'in')
    CROSS JOIN LATERAL (
        -- What the sender took back or gave up.
        SELECT coalesce(sum(x.qty), 0) AS qty FROM public.transfer_leg x
        WHERE (x.operator_id, x.transfer_id) = (o.operator_id, o.transfer_id)
          AND x.kind NOT IN ('out', 'in')
    ) s
    WHERE o.kind = 'out' AND coalesce(i.qty, 0) + s.qty < o.qty
    ORDER BY o.created_at, o.transfer_id
""")
_LOCK_RESERVATION = text("""
    SELECT cancel_event_id FROM public.stock_reservation WHERE id = :id FOR UPDATE
""")
_CANCEL = text("""
    UPDATE public.stock_reservation SET cancel_event_id = :event WHERE id = :id
""")
_LOCK_HOLD = text("""
    SELECT lift_event_id FROM public.stock_hold WHERE event_id = :id FOR UPDATE
""")
_LIFT = text("""
    UPDATE public.stock_hold SET lift_event_id = :event WHERE event_id = :id
""")


@dataclass(frozen=True)
class Done:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: StockResult
    created: bool


@contextmanager
def refusals(taken: str | None = None) -> Iterator[None]:
    """Name what the database refused. `taken` is the code for a duplicate."""
    try:
        yield
    except DBAPIError as exc:
        code = getattr(exc.orig, "sqlstate", None) or ""
        if code in _CODES:
            status, name = _CODES[code]
            raise Refused(status, name) from exc
        if code == "23505" and taken is not None:
            raise Refused(409, taken) from exc
        raise


def run_stock(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    action: str,
    name: str,
    field: str,
    at: datetime,
    payload: dict[str, JsonValue],
    write: Callable[[Connection, dict[str, Any]], None],
    result_id: UUID | None = None,
) -> Done:
    access.read(subject, binding, action)
    scope = binding.scope
    base = dict(
        operator=scope.operator_id,
        site=scope.site_id,
        entity=scope.entity_id,
        actor=scope.principal_id,
        event=key,
    )

    def guarded(conn: Connection) -> None:
        # A count leaves out what has not happened yet, so stock must do the same.
        now = conn.execute(_NOW, {"site": scope.site_id}).one().now
        require_time(at, now, None, field)
        write(conn, base)

    receipt, created = run_command(
        access, subject, binding, key, name, at, payload,
        guarded,
    )  # fmt: skip
    return Done(
        StockResult(
            receipt=CommandReceipt(
                event_id=receipt.event_id, accepted_at=receipt.accepted_at
            ),
            id=result_id or receipt.event_id,
        ),
        created,
    )


def exact(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _plain(value: Decimal | None) -> str | None:
    return None if value is None else exact(value)


def _item(rows: list[Mapping[str, Any]], day: date) -> ItemStock:
    lots = []
    known, complete = Decimal(0), True
    for row in rows:
        if row["lot_id"] is None:
            continue
        status, usable = row["status"], row["usable"]
        if row["expiry"] is not None and row["expiry"] < day:
            status, usable = "expired", Decimal(0)
        complete = complete and usable is not None
        known += usable or 0
        lots.append(
            LotStock(
                lot_id=row["lot_id"],
                lot_code=row["lot_code"],
                expiry=row["expiry"],
                status=status,
                on_hand=_plain(row["on_hand"]),
                reserved=exact(row["reserved"]),
                usable=_plain(usable),
            )
        )
    first = rows[0]
    return ItemStock(
        item_id=first["item_id"],
        code=first["code"],
        base_unit=first["base_unit"],
        usable=exact(known) if lots and complete else None,
        known_usable=exact(known),
        lots=tuple(lots),
    )


def stock_at(conn: Connection, site_id: UUID, day: date | None = None) -> Availability:
    """The stock of the active scope. Without a day, today at the site."""
    clock = conn.execute(_NOW, {"site": site_id}).one()
    if day is not None and day < clock.today:
        raise Refused(422, "day_in_past", ("day",))
    chosen = day or clock.today
    grouped: dict[UUID, list[Mapping[str, Any]]] = {}
    for row in conn.execute(_STOCK).mappings():
        grouped.setdefault(row["item_id"], []).append(dict(row))
    return Availability(
        as_of=clock.now,
        day=chosen,
        items=tuple(_item(rows, chosen) for rows in grouped.values()),
    )


def read_availability(
    access: Access, subject: str, binding: Binding, day: date | None = None
) -> Availability:
    access.read(subject, binding, "stock.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        return stock_at(conn, binding.scope.site_id, day)


def reserve(
    access: Access, subject: str, binding: Binding, key: UUID, request: ReserveRequest
) -> Done:
    def write(conn: Connection, base: dict[str, Any]) -> None:
        values = dict(
            **base,
            lot=request.lot_id,
            source=request.source_ref,
            quantity=Decimal(request.quantity),
            expires=request.expires_at,
        )
        with refusals("already_reserved"):
            conn.execute(_RESERVE, values)

    return run_stock(
        access, subject, binding, key, "stock.reserve", "stock.reserved",
        "reserved_at", request.reserved_at, request.model_dump(mode="json"), write,
    )  # fmt: skip


def hold_lot(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    lot_id: UUID,
    request: StockHoldRequest,
) -> Done:
    def write(conn: Connection, base: dict[str, Any]) -> None:
        if conn.execute(_LOT, {"lot": lot_id}).one_or_none() is None:
            raise Refused(404, "not_found")
        conn.execute(_HOLD, dict(**base, lot=lot_id, reason=request.reason))

    return run_stock(
        access, subject, binding, key, "stock.hold", "stock.held", "held_at", request.held_at,
        {"lot_id": str(lot_id), **request.model_dump(mode="json")}, write,
    )  # fmt: skip


def _closing(
    lock: TextClause, close: TextClause, target: UUID, already: str
) -> Callable[[Connection, dict[str, Any]], None]:
    def write(conn: Connection, base: dict[str, Any]) -> None:
        row = conn.execute(lock, {"id": target}).one_or_none()
        if row is None:
            raise Refused(404, "not_found")
        if row[0] is not None:
            raise Refused(409, already, retry="after_refresh")
        conn.execute(close, {"id": target, "event": base["event"]})

    return write


def cancel_reservation(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    reservation_id: UUID,
    request: CancelRequest,
) -> Done:
    return run_stock(
        access, subject, binding, key, "stock.reserve", "stock.reservation_cancelled",
        "cancelled_at", request.cancelled_at,
        {"reservation_id": str(reservation_id), **request.model_dump(mode="json")},
        _closing(_LOCK_RESERVATION, _CANCEL, reservation_id, "already_cancelled"),
        reservation_id,
    )  # fmt: skip


def lift_hold(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    hold_id: UUID,
    request: LiftRequest,
) -> Done:
    return run_stock(
        access, subject, binding, key, "stock.hold", "stock.hold_lifted",
        "lifted_at", request.lifted_at,
        {"hold_id": str(hold_id), **request.model_dump(mode="json")},
        _closing(_LOCK_HOLD, _LIFT, hold_id, "already_lifted"),
        hold_id,
    )  # fmt: skip


def _leg(
    conn: Connection,
    base: dict[str, Any],
    kind: str,
    transfer: UUID,
    lot: UUID,
    quantity: str,
    other: tuple[UUID, UUID | None],
) -> None:
    described = conn.execute(_LOT, {"lot": lot}).mappings().one_or_none()
    if described is None:
        raise Refused(422, "unknown_lot", ("lot_id",))
    values = dict(
        **base,
        **described,
        kind=kind,
        transfer=transfer,
        lot=lot,
        quantity=Decimal(quantity),
        other_site=other[0],
        other_entity=other[1],
    )
    with refusals("already_received"):
        conn.execute(_LEG, values)


def send_transfer(
    access: Access, subject: str, binding: Binding, key: UUID, request: SendRequest
) -> Done:
    other = (request.to_site_id, request.to_entity_id)

    def write(conn: Connection, base: dict[str, Any]) -> None:
        if other == (binding.scope.site_id, binding.scope.entity_id):
            raise Refused(422, "same_place", ("to_site_id", "to_entity_id"))
        try:
            _leg(conn, base, "out", key, request.lot_id, request.quantity, other)
        except DBAPIError as exc:
            # Only the destination comes from the caller without another check.
            if getattr(exc.orig, "sqlstate", None) == "23503":
                raise Refused(422, "unknown_destination", ("to_site_id",)) from exc
            raise

    return run_stock(
        access, subject, binding, key, "stock.transfer", "stock.sent",
        "sent_at", request.sent_at, request.model_dump(mode="json"), write,
    )  # fmt: skip


def receive_transfer(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    transfer_id: UUID,
    request: ReceiveRequest,
) -> Done:
    def write(conn: Connection, base: dict[str, Any]) -> None:
        sent = conn.execute(
            _SENT,
            dict(transfer=transfer_id, site=base["site"], entity=base["entity"]),
        ).one_or_none()
        if sent is None:
            raise Refused(404, "not_found")
        _leg(
            conn, base, "in", transfer_id, request.lot_id, request.quantity,
            (sent.site_id, sent.entity_id),
        )  # fmt: skip

    return run_stock(
        access, subject, binding, key, "stock.transfer", "stock.received",
        "received_at", request.received_at,
        {"transfer_id": str(transfer_id), **request.model_dump(mode="json")},
        write, transfer_id,
    )  # fmt: skip


def read_transfers(access: Access, subject: str, binding: Binding) -> TransferList:
    """Goods on their way to or from this scope, and arrivals with some missing."""
    access.read(subject, binding, "stock.read")
    scope = binding.scope
    with scoped_transaction(access.engine, scope) as conn:
        rows = conn.execute(
            _TRANSFERS, {"site": scope.site_id, "entity": scope.entity_id}
        ).mappings()
        return TransferList(
            transfers=tuple(
                Transfer(
                    **{
                        **row,
                        "sent": exact(row["sent"]),
                        "received": _plain(row["received"]),
                        "missing": _plain(row["missing"]),
                    }
                )
                for row in rows
            )
        )
