"""Wire contract for received goods and their labels, version 1."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from app.sessions.contracts import (
    CommandReceipt,
    Model,
    PositiveQuantity,
    Quantity,
    Serial,
)

CONTRACT_VERSION = "1.0.0"

# A code as printed by the supplier, without space around it.
Printed = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100),
]


class Unit(Model):
    """One `name` holds `factor` base units."""

    conversion_id: UUID
    name: str
    factor: Quantity


class StockItem(Model):
    item_id: UUID
    code: str
    base_unit: str
    units: tuple[Unit, ...]


class ItemList(Model):
    items: tuple[StockItem, ...]


class PackUnit(Model):
    name: Printed
    factor: PositiveQuantity


class AddItemRequest(Model):
    """The base unit is always a unit to receive in. `packs` adds larger ones."""

    added_at: AwareDatetime
    code: Printed
    base_unit: Printed
    packs: Annotated[tuple[PackUnit, ...], Field(max_length=20)] = ()

    @model_validator(mode="after")
    def distinct_units(self) -> "AddItemRequest":
        names = [self.base_unit, *(pack.name for pack in self.packs)]
        if len(set(names)) != len(names):
            raise ValueError("Each unit needs its own name")
        return self


class ReceivedLine(Model):
    """One lot of one item. With `serials`, every base unit gets its own label."""

    item_id: UUID
    conversion_id: UUID
    quantity: PositiveQuantity
    lot_code: Printed
    expiry: date | None
    serials: Annotated[tuple[Serial, ...], Field(max_length=1000)] = ()

    @model_validator(mode="after")
    def distinct_serials(self) -> "ReceivedLine":
        if len(set(self.serials)) != len(self.serials):
            raise ValueError("Each label is used once")
        return self


class ReceiveGoodsRequest(Model):
    """`external_ref` is the number on the delivery note of `source`."""

    received_at: AwareDatetime
    source: Printed
    external_ref: Printed
    lines: Annotated[tuple[ReceivedLine, ...], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def distinct_labels(self) -> "ReceiveGoodsRequest":
        labels = [serial for line in self.lines for serial in line.serials]
        if len(set(labels)) != len(labels):
            raise ValueError("Each label is used once")
        return self


class ReceivingResult(Model):
    receipt: CommandReceipt
    id: UUID


class ReceiptLine(Model):
    line: int
    item_code: str
    quantity: Quantity
    unit: str
    base_quantity: Quantity
    base_unit: str
    lot_code: str
    expiry: date | None
    labels: int


class GoodsReceipt(Model):
    receipt_id: UUID
    source: str
    external_ref: str
    recorded_at: datetime
    recorded_by: UUID
    lines: tuple[ReceiptLine, ...]


class ReceiptList(Model):
    """The newest first. `more` says that older ones are left out."""

    receipts: tuple[GoodsReceipt, ...]
    more: bool


def whole(quantity: Decimal) -> bool:
    return quantity == quantity.to_integral_value()
