"""Wire contract for usable stock, version 1."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime

from app.sessions.contracts import (
    CommandReceipt,
    Model,
    PositiveQuantity,
    Quantity,
    Reason,
)

CONTRACT_VERSION = "1.0.0"

Status = Literal["usable", "expired", "held", "unknown"]


class LotStock(Model):
    """`usable` is null when the stock is not known. Never read that as zero.

    `on_hand` can be negative if more was used than received.
    """

    lot_id: UUID
    lot_code: str
    expiry: date | None
    status: Status
    on_hand: str | None
    reserved: Quantity
    usable: Quantity | None


class ItemStock(Model):
    """`usable` adds up the lots. It is null if any unexpired lot is unknown, or
    if there is no lot. `known_usable` leaves the unknown lots out."""

    item_id: UUID
    code: str
    base_unit: str
    usable: Quantity | None
    known_usable: Quantity
    lots: tuple[LotStock, ...]


class Availability(Model):
    """Stock now. A later `day` only decides which lots have expired by then."""

    as_of: datetime
    day: date
    items: tuple[ItemStock, ...]


class StockResult(Model):
    receipt: CommandReceipt
    id: UUID


class ReserveRequest(Model):
    """`source_ref` says what the stock is for, such as a session."""

    reserved_at: AwareDatetime
    lot_id: UUID
    quantity: PositiveQuantity
    source_ref: UUID
    expires_at: AwareDatetime


class CancelRequest(Model):
    cancelled_at: AwareDatetime


class StockHoldRequest(Model):
    held_at: AwareDatetime
    reason: Reason


class LiftRequest(Model):
    lifted_at: AwareDatetime


class SendRequest(Model):
    sent_at: AwareDatetime
    lot_id: UUID
    quantity: PositiveQuantity
    to_site_id: UUID
    to_entity_id: UUID | None


class ReceiveRequest(Model):
    """The receiver's own lot, with the same item code, lot code and expiry."""

    received_at: AwareDatetime
    lot_id: UUID
    quantity: PositiveQuantity


class Transfer(Model):
    """`received` is null while the goods are on their way."""

    transfer_id: UUID
    direction: Literal["sent", "incoming"]
    item_code: str
    base_unit: str
    lot_code: str
    expiry: date | None
    sent_at: datetime
    sent: Quantity
    received: Quantity | None
    missing: Quantity | None


class TransferList(Model):
    transfers: tuple[Transfer, ...]
