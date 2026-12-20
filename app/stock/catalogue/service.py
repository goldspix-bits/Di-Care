"""Exact catalogue quantities and scoped receipt and serial commands."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import UUID

from sqlalchemy import Engine, text

from app.identity.scope import Scope, scoped_transaction


class CatalogueRejected(ValueError):
    """The stock fact is invalid."""


def exact_quantity(value: str | Decimal) -> Decimal:
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError) as exc:
        raise CatalogueRejected("Invalid quantity") from exc
    if (
        not number.is_finite()
        or number <= 0
        or number != number.quantize(Decimal("0.000001"))
        or number >= Decimal("100000000000000")
    ):
        raise CatalogueRejected("Quantity is not exact, positive numeric(20,6)")
    return number


def convert(quantity: str | Decimal, factor: str | Decimal) -> Decimal:
    return exact_quantity(exact_quantity(quantity) * exact_quantity(factor))


def normalized_serial(value: str) -> str:
    result = value.strip().upper()
    if not result:
        raise CatalogueRejected("Serial is required")
    return result


@dataclass(frozen=True)
class Catalogue:
    engine: Engine

    def add_item(self, scope: Scope, id: UUID, code: str, base_unit: str) -> None:
        if not code or not base_unit:
            raise CatalogueRejected("Code and base unit are required")
        with scoped_transaction(self.engine, scope) as conn:
            conn.execute(
                text("""INSERT INTO public.stock_item
                (operator_id,site_id,entity_id,id,code,base_unit,actor_id)
                VALUES (:operator,:site,:entity,:id,:code,:unit,:actor)"""),
                dict(
                    operator=scope.operator_id,
                    site=scope.site_id,
                    entity=scope.entity_id,
                    id=id,
                    code=code,
                    unit=base_unit,
                    actor=scope.principal_id,
                ),
            )

    def add_conversion(
        self,
        scope: Scope,
        id: UUID,
        item_id: UUID,
        revision: int,
        from_unit: str,
        factor: str,
    ) -> None:
        if revision <= 0 or not from_unit:
            raise CatalogueRejected("Invalid conversion")
        with scoped_transaction(self.engine, scope) as conn:
            conn.execute(
                text("""INSERT INTO public.unit_conversion
                (operator_id,site_id,entity_key,id,item_id,revision,from_unit,factor,actor_id)
                VALUES (:operator,:site,:entity,:id,:item,:revision,:unit,:factor,:actor)"""),
                dict(
                    operator=scope.operator_id,
                    site=scope.site_id,
                    entity=str(scope.entity_id) if scope.entity_id else "site",
                    id=id,
                    item=item_id,
                    revision=revision,
                    unit=from_unit,
                    factor=exact_quantity(factor),
                    actor=scope.principal_id,
                ),
            )

    def issue_label(
        self,
        scope: Scope,
        id: UUID,
        serial: str,
        owner: str,
        max_uses: int,
        location: str,
        lot_id: UUID | None = None,
        allocation_id: UUID | None = None,
        patient_ref: UUID | None = None,
        provenance_ref: str | None = None,
    ) -> None:
        serial = normalized_serial(serial)
        if max_uses <= 0:
            raise CatalogueRejected("Maximum uses must be positive")
        if owner == "OPERATOR":
            if location != "WAREHOUSE" or lot_id is None or allocation_id is None:
                raise CatalogueRejected("Operator label requires warehouse GRN lineage")
        elif owner == "BYO":
            if (
                lot_id is not None
                or allocation_id is not None
                or patient_ref is None
                or not provenance_ref
                or not provenance_ref.strip()
            ):
                raise CatalogueRejected(
                    "BYO needs patient and provenance without receipt"
                )
        else:
            raise CatalogueRejected("Unknown owner")
        with scoped_transaction(self.engine, scope) as conn:
            conn.execute(
                text("""INSERT INTO public.serial_unit
                (operator_id,site_id,entity_id,id,serial,lot_id,lot_receipt_id,owner,
                 patient_ref,provenance_ref,issued_location,max_uses,actor_id)
                VALUES (:operator,:site,:entity,:id,:serial,:lot,:allocation,:owner,
                 :patient,:provenance,:location,:max_uses,:actor)"""),
                dict(
                    operator=scope.operator_id,
                    site=scope.site_id,
                    entity=scope.entity_id,
                    id=id,
                    serial=serial,
                    lot=lot_id,
                    allocation=allocation_id,
                    owner=owner,
                    patient=patient_ref,
                    provenance=provenance_ref,
                    location=location,
                    max_uses=max_uses,
                    actor=scope.principal_id,
                ),
            )

    def receive(
        self,
        scope: Scope,
        receipt_id: UUID,
        source: str,
        external_ref: str,
        line_id: UUID,
        item_id: UUID,
        conversion_id: UUID,
        input_qty: str,
        lot_id: UUID,
        lot_code: str,
        expiry: date | None,
        allocation_id: UUID,
    ) -> Decimal:
        if not source or not external_ref or not lot_code:
            raise CatalogueRejected("Receipt source and lot are required")
        key = str(scope.entity_id) if scope.entity_id else "site"
        common = dict(
            operator=scope.operator_id,
            site=scope.site_id,
            entity=scope.entity_id,
            key=key,
            actor=scope.principal_id,
        )
        with scoped_transaction(self.engine, scope) as conn:
            factor = conn.scalar(
                text("""SELECT factor FROM public.unit_conversion
                WHERE operator_id=:operator AND site_id=:site AND entity_key=:key
                AND id=:conversion AND item_id=:item"""),
                dict(common, conversion=conversion_id, item=item_id),
            )
            if factor is None:
                raise CatalogueRejected("Conversion does not match item")
            base_qty = convert(input_qty, factor)
            conn.execute(
                text("""INSERT INTO public.goods_receipt
                (operator_id,site_id,entity_id,id,source,external_ref,actor_id)
                VALUES (:operator,:site,:entity,:id,:source,:ref,:actor)"""),
                dict(common, id=receipt_id, source=source, ref=external_ref),
            )
            conn.execute(
                text("""INSERT INTO public.receipt_line
                (operator_id,site_id,entity_key,id,receipt_id,line,item_id,conversion_id,input_qty,base_qty,actor_id)
                VALUES (:operator,:site,:key,:id,:receipt,1,:item,:conversion,:qty,:base,:actor)"""),
                dict(
                    common,
                    id=line_id,
                    receipt=receipt_id,
                    item=item_id,
                    conversion=conversion_id,
                    qty=exact_quantity(input_qty),
                    base=base_qty,
                ),
            )
            conn.execute(
                text("""INSERT INTO public.stock_lot
                (operator_id,site_id,entity_key,id,item_id,lot_code,expiry,actor_id)
                VALUES (:operator,:site,:key,:id,:item,:code,:expiry,:actor)"""),
                dict(common, id=lot_id, item=item_id, code=lot_code, expiry=expiry),
            )
            conn.execute(
                text("""INSERT INTO public.lot_receipt
                (operator_id,site_id,entity_key,id,line_id,item_id,lot_id,qty,actor_id)
                VALUES (:operator,:site,:key,:id,:line,:item,:lot,:qty,:actor)"""),
                dict(
                    common,
                    id=allocation_id,
                    line=line_id,
                    item=item_id,
                    lot=lot_id,
                    qty=base_qty,
                ),
            )
        return base_qty

    def add_recipe(
        self,
        scope: Scope,
        id: UUID,
        code: str,
        revision: int,
        components: list[tuple[UUID, UUID, str]],
    ) -> None:
        if not code or revision <= 0 or not components:
            raise CatalogueRejected("Recipe code, revision and components required")
        key = str(scope.entity_id) if scope.entity_id else "site"
        common = dict(
            operator=scope.operator_id,
            site=scope.site_id,
            entity=scope.entity_id,
            key=key,
            actor=scope.principal_id,
        )
        with scoped_transaction(self.engine, scope) as conn:
            conn.execute(
                text("""INSERT INTO public.kit_recipe
                (operator_id,site_id,entity_id,id,code,revision,actor_id)
                VALUES (:operator,:site,:entity,:id,:code,:revision,:actor)"""),
                dict(common, id=id, code=code, revision=revision),
            )
            for line, (component_id, item_id, qty) in enumerate(components, 1):
                conn.execute(
                    text("""INSERT INTO public.recipe_component
                    (operator_id,site_id,entity_key,id,recipe_id,line,item_id,qty,actor_id)
                    VALUES (:operator,:site,:key,:id,:recipe,:line,:item,:qty,:actor)"""),
                    dict(
                        common,
                        id=component_id,
                        recipe=id,
                        line=line,
                        item=item_id,
                        qty=exact_quantity(qty),
                    ),
                )

    def trace(
        self, scope: Scope, serial: str
    ) -> tuple[str, str | None, str | None] | None:
        with scoped_transaction(self.engine, scope) as conn:
            row = conn.execute(
                text("""SELECT s.owner,l.lot_code,g.external_ref
                FROM public.serial_unit s
                LEFT JOIN public.stock_lot l ON (l.operator_id,l.site_id,l.entity_key,l.id)=
                    (s.operator_id,s.site_id,s.entity_key,s.lot_id)
                LEFT JOIN public.lot_receipt a ON (a.operator_id,a.site_id,a.entity_key,a.id)=
                    (s.operator_id,s.site_id,s.entity_key,s.lot_receipt_id)
                LEFT JOIN public.receipt_line r ON (r.operator_id,r.site_id,r.entity_key,r.id)=
                    (a.operator_id,a.site_id,a.entity_key,a.line_id)
                LEFT JOIN public.goods_receipt g ON (g.operator_id,g.site_id,g.entity_key,g.id)=
                    (r.operator_id,r.site_id,r.entity_key,r.receipt_id)
                WHERE s.operator_id=:operator AND s.normalized_serial=:serial"""),
                dict(operator=scope.operator_id, serial=normalized_serial(serial)),
            ).one_or_none()
            return (row.owner, row.lot_code, row.external_ref) if row else None
