"""Wire contract for labels printed again and goods sent back, version 1."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from app.sessions.contracts import (
    CommandReceipt,
    Model,
    PositiveQuantity,
    Quantity,
    Reason,
    Serial,
)
from app.stock.issue.contracts import SerialDetail, SerialState
from app.stock.receiving.contracts import Printed

CONTRACT_VERSION = "1.0.0"


class ReprintRequest(Model):
    printed_at: AwareDatetime
    reason: Reason


class Reprint(Model):
    printed_at: datetime
    printed_by: UUID
    reason: str


class LabelView(Model):
    """Where a label comes from. It never says who was treated with the unit."""

    serial: str
    item_code: str
    lot_code: str
    expiry: date | None
    state: SerialState | SerialDetail
    source: str
    external_ref: str
    labelled_at: datetime
    labelled_by: UUID
    # The newest first, at most 50.
    reprints: tuple[Reprint, ...]
    reprint_count: int
    # The unit went to another place. Its state is DISCARDED here.
    sent_away: bool = False


class LabelResult(Model):
    receipt: CommandReceipt
    label: LabelView


class SupplierReturnRequest(Model):
    """One lot on one return note: a quantity, or the label of each unit."""

    returned_at: AwareDatetime
    supplier: Printed
    external_ref: Printed
    lot_id: UUID
    quantity: PositiveQuantity | None = None
    serials: Annotated[tuple[Serial, ...], Field(max_length=1000)] = ()
    reason: Reason

    @model_validator(mode="after")
    def one_way_to_count(self) -> "SupplierReturnRequest":
        if (self.quantity is None) == (not self.serials):
            raise ValueError("Give a quantity or the labels, not both")
        if len(set(self.serials)) != len(self.serials):
            raise ValueError("Each label is named once")
        return self


class SupplierReturn(Model):
    return_id: UUID
    supplier: str
    external_ref: str
    item_code: str
    base_unit: str
    lot_code: str
    quantity: Quantity
    serials: tuple[str, ...]
    reason: str
    returned_at: datetime
    returned_by: UUID


class SupplierReturns(Model):
    """The newest first. `more` says that older ones are left out."""

    returns: tuple[SupplierReturn, ...]
    more: bool


class SupplierReturnResult(Model):
    receipt: CommandReceipt
    supplier_return: SupplierReturn


Refusal = Literal["never", "after_refresh"]
