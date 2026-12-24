"""Count the stock of the first day, have it signed, and post it once."""

import json
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.identity.access import Access, Binding
from app.identity.proof import use_proof
from app.identity.scope import scoped_transaction
from app.sessions.lifecycle import CLOCK_TOLERANCE, Refused
from app.sessions.service import run_command, to_receipt
from app.stock.catalogue.service import CatalogueRejected, convert
from app.stock.opening.contracts import (
    SOURCE,
    OpeningCount,
    OpeningCountRequest,
    OpeningCounts,
    OpeningPost,
    OpeningResult,
    OpeningSignature,
)
from app.stock.receiving.contracts import ReceiptLine, ReceivedLine, whole
from app.stock.receiving.service import exact, post_receipt

SIGN = "stock.opening.sign"
_REFUSED: dict[str, tuple[int, str, Literal["never", "after_refresh"]]] = {
    "23505": (409, "already_signed", "after_refresh"),
    "DC016": (403, "step_up_required", "never"),
    "DC110": (404, "not_found", "never"),
    "DC111": (403, "not_independent", "never"),
    "DC112": (409, "not_signed", "after_refresh"),
}
_LINES: TypeAdapter[tuple[ReceivedLine, ...]] = TypeAdapter(tuple[ReceivedLine, ...])
_ADD = text("""
    INSERT INTO public.opening_count (operator_id, site_id, entity_id, id, lines, actor_id)
    VALUES (:operator, :site, :entity, :id, CAST(:lines AS jsonb), :actor)
""")
_SIGN = text("""
    INSERT INTO public.opening_signature
        (operator_id, site_id, entity_id, id, count_id, verdict, reason, proof_id, actor_id)
    VALUES (:operator, :site, :entity, :id, :count, :verdict, :reason, :proof, :actor)
""")
_COUNTS = """
    SELECT c.id, c.lines, c.actor_id, c.created_at, s.verdict, s.reason,
           s.actor_id AS signed_by, s.created_at AS signed_at, g.id AS receipt_id
    FROM public.opening_count c
    LEFT JOIN public.opening_signature s
      ON (s.operator_id, s.site_id, s.entity_key, s.count_id)
         = (c.operator_id, c.site_id, c.entity_key, c.id)
    LEFT JOIN public.goods_receipt g
      ON (g.operator_id, g.site_id, g.entity_key, g.source, g.external_ref)
         = (c.operator_id, c.site_id, c.entity_key, :source, c.id::text)
"""
_UNITS = text("""
    SELECT u.id, u.item_id, u.from_unit, u.factor, i.code, i.base_unit
    FROM public.unit_conversion u
    JOIN public.stock_item i ON (i.operator_id, i.site_id, i.entity_key, i.id)
        = (u.operator_id, u.site_id, u.entity_key, u.item_id)
    WHERE u.id = ANY(:ids)
""")
_KNOWN_LOT = text("""
    SELECT EXISTS (SELECT FROM public.stock_lot WHERE item_id = :item AND lot_code = :code)
""")
Done = tuple[OpeningResult, bool]


def _views(conn: Connection, where: str, **values: Any) -> tuple[OpeningCount, ...]:
    rows = conn.execute(text(_COUNTS + where), {"source": SOURCE, **values}).all()
    counted = [_LINES.validate_python(row.lines) for row in rows]
    units = _units(conn, [line for lines in counted for line in lines])
    return tuple(
        OpeningCount(
            count_id=row.id,
            state="in_stock"
            if row.receipt_id
            else "open"
            if row.verdict is None
            else "signed"
            if row.verdict == "sign"
            else "returned",
            counted_by=row.actor_id,
            recorded_at=row.created_at,
            signed_by=row.signed_by,
            signed_at=row.signed_at,
            reason=row.reason,
            lines=tuple(
                ReceiptLine(
                    line=n,
                    item_code=units[line.conversion_id].code,
                    quantity=line.quantity,
                    unit=units[line.conversion_id].from_unit,
                    base_quantity=exact(
                        convert(line.quantity, units[line.conversion_id].factor)
                    ),
                    base_unit=units[line.conversion_id].base_unit,
                    lot_code=line.lot_code,
                    expiry=line.expiry,
                    labels=len(line.serials),
                )
                for n, line in enumerate(lines, 1)
            ),
        )
        for row, lines in zip(rows, counted, strict=True)
    )


def _units(conn: Connection, lines: list[ReceivedLine]) -> dict[UUID, Any]:
    ids = list({line.conversion_id for line in lines})
    return {row.id: row for row in conn.execute(_UNITS, {"ids": ids})}


def _run(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    name: str,
    at: datetime,
    payload: dict[str, Any],
    count_id: UUID,
    write: Callable[[Connection, dict[str, Any]], None],
) -> Done:
    scope = binding.scope
    base = dict(
        operator=scope.operator_id,
        site=scope.site_id,
        entity=scope.entity_id,
        scope=str(scope.entity_id) if scope.entity_id else "site",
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

    receipt, created = run_command(
        access, subject, binding, key, name, at, payload, guarded
    )
    with scoped_transaction(access.engine, scope) as conn:
        (count,) = _views(conn, " WHERE c.id = :id", id=count_id)
    return OpeningResult(receipt=to_receipt(receipt), count=count), created


def record_count(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    request: OpeningCountRequest,
) -> Done:
    """Save the count for a signature. Nothing is in stock yet."""
    access.read(subject, binding, "stock.receive")
    body = request.model_dump(mode="json")

    def write(conn: Connection, base: dict[str, Any]) -> None:
        # Refuse here what could never be posted, while the shelf is still in sight.
        units = _units(conn, list(request.lines))
        for n, line in enumerate(request.lines):
            unit = units.get(line.conversion_id)
            if unit is None or unit.item_id != line.item_id:
                raise Refused(422, "unknown_unit", (f"lines.{n}.conversion_id",))
            try:
                quantity: Decimal = convert(line.quantity, unit.factor)
            except CatalogueRejected as exc:
                raise Refused(
                    422, "quantity_not_exact", (f"lines.{n}.quantity",)
                ) from exc
            if line.serials and not (whole(quantity) and quantity == len(line.serials)):
                raise Refused(422, "label_count_differs", (f"lines.{n}.serials",))
            _refuse_known_lot(conn, n, line)
        conn.execute(_ADD, dict(base, id=key, lines=json.dumps(body["lines"])))

    return _run(
        access, subject, binding, key, "stock.opening_counted", request.counted_at,
        body, key, write,
    )  # fmt: skip


def _refuse_known_lot(conn: Connection, n: int, line: ReceivedLine) -> None:
    """A lot with a history is corrected with a normal count, or it would count twice."""
    if conn.scalar(_KNOWN_LOT, {"item": line.item_id, "code": line.lot_code}):
        raise Refused(409, "lot_already_in_stock", (f"lines.{n}.lot_code",))


def sign_count(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    count_id: UUID,
    request: OpeningSignature,
) -> Done:
    """Only the centre lead, with a second factor, and never on their own count."""
    access.read(subject, binding, SIGN)

    def write(conn: Connection, base: dict[str, Any]) -> None:
        use_proof(conn, request.proof_id, SIGN, f"opening/{count_id}", key)
        conn.execute(
            _SIGN,
            dict(
                base, id=key, count=count_id, verdict=request.verdict,
                reason=request.reason, proof=request.proof_id,
            ),
        )  # fmt: skip

    return _run(
        access, subject, binding, key, "stock.opening_signed", request.signed_at,
        {"count_id": str(count_id), **request.model_dump(mode="json")}, count_id, write,
    )  # fmt: skip


def post_count(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    count_id: UUID,
    request: OpeningPost,
) -> Done:
    """Put exactly the signed lines into stock, with their labels."""
    access.read(subject, binding, "stock.receive")

    def write(conn: Connection, base: dict[str, Any]) -> None:
        saved = conn.scalar(
            text("SELECT lines FROM public.opening_count WHERE id = :id"),
            {"id": count_id},
        )
        if saved is None:
            raise Refused(404, "not_found")
        lines = _LINES.validate_python(saved)
        posted = conn.scalar(
            text("""SELECT EXISTS (SELECT FROM public.goods_receipt
                    WHERE source = :source AND external_ref = :ref)"""),
            {"source": SOURCE, "ref": str(count_id)},
        )
        if posted:
            raise Refused(409, "already_received", retry="after_refresh")
        # A delivery of the same lot may have arrived since the count.
        for n, line in enumerate(lines):
            _refuse_known_lot(conn, n, line)
        post_receipt(conn, base, key, SOURCE, str(count_id), lines)

    return _run(
        access, subject, binding, key, "stock.opening_posted", request.posted_at,
        {"count_id": str(count_id), **request.model_dump(mode="json")}, count_id, write,
    )  # fmt: skip


def read_counts(access: Access, subject: str, binding: Binding) -> OpeningCounts:
    access.read(subject, binding, "stock.opening.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        return OpeningCounts(
            counts=_views(conn, " ORDER BY c.created_at DESC, c.id LIMIT 50")
        )
