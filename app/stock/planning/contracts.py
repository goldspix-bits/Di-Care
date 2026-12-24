"""Wire contract for the stock that a day needs, version 1."""

from datetime import date, datetime
from uuid import UUID

from app.sessions.contracts import Model, Quantity

CONTRACT_VERSION = "1.0.0"


class Need(Model):
    """`usable` and `short` are null when the stock of the item is not known."""

    item_code: str
    base_unit: str
    needed: Quantity
    usable: Quantity | None
    short: Quantity | None


class KitNeed(Model):
    """What the day needs if every open session uses this kit."""

    code: str
    revision: int
    lines: tuple[Need, ...]


class DayPlan(Model):
    """`sessions` are booked and have not started. Every one also needs a dialyzer."""

    day: date
    sessions: int
    kits: tuple[KitNeed, ...]
    dialyzers_ready: int
    dialyzers_short: int


class Reservation(Model):
    reservation_id: UUID
    lot_id: UUID
    item_code: str
    base_unit: str
    lot_code: str
    quantity: Quantity
    expires_at: datetime
    reserved_by: UUID


class LotHold(Model):
    hold_id: UUID
    lot_id: UUID
    item_code: str
    lot_code: str
    reason: str
    held_at: datetime
    held_by: UUID


class SetAside(Model):
    """Every open reservation and hold, at most 200 of each."""

    reservations: tuple[Reservation, ...]
    holds: tuple[LotHold, ...]
