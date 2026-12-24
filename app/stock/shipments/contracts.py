"""Wire contract for goods sent from one place of an operator to another, version 1."""

from datetime import date, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from app.sessions.contracts import Model, PositiveQuantity, Quantity, Reason, Serial

CONTRACT_VERSION = "1.0.0"


class Goods(Model):
    """A quantity, or the label of each unit."""

    quantity: PositiveQuantity | None = None
    serials: Annotated[tuple[Serial, ...], Field(max_length=1000)] = ()

    @model_validator(mode="after")
    def one_way_to_count(self) -> Self:
        if (self.quantity is None) == (not self.serials):
            raise ValueError("Give a quantity or the labels, not both")
        if len(set(self.serials)) != len(self.serials):
            raise ValueError("Each label is named once")
        return self


class ShipmentRequest(Goods):
    sent_at: AwareDatetime
    lot_id: UUID
    to_site_id: UUID
    to_entity_id: UUID | None


class ArrivalRequest(Goods):
    """What really arrived. The rest stays open until the sender settles it."""

    received_at: AwareDatetime


class SettlementRequest(Goods):
    """`back` puts the goods into the sender's stock again. `lost` gives them up."""

    settled_at: AwareDatetime
    outcome: Literal["back", "lost"]
    reason: Reason


class Place(Model):
    site_id: UUID
    entity_id: UUID | None
    name: str


class Shipment(Model):
    """`open` is what neither arrived nor was settled."""

    transfer_id: UUID
    direction: Literal["sent", "incoming"]
    other: Place
    item_code: str
    base_unit: str
    lot_code: str
    expiry: date | None
    sent_at: datetime
    sent: Quantity
    received: Quantity | None
    open: Quantity
    open_serials: tuple[str, ...]


class ShipmentBoard(Model):
    """Every shipment with something open, the oldest first, at most 200."""

    shipments: tuple[Shipment, ...]
    places: tuple[Place, ...]
