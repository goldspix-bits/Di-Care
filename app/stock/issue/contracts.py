"""Wire contract for accepted serial uses and stock lookups, version 1."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from app.finance.contracts.pricing import ServiceDisposition
from app.sessions.contracts import (
    CommandReceipt,
    Model,
    PositiveQuantity,
    Reason,
    Serial,
    SessionView,
)

CONTRACT_VERSION = "1.3.0"

Signed = Annotated[str, StringConstraints(pattern=r"^-?[0-9]{1,14}(\.[0-9]{1,6})?$")]
SerialState = Literal["AVAILABLE", "EXHAUSTED", "DISCARDED", "HELD"]
# UNTESTED: used, and waiting for the test after its cleaning.
SerialDetail = Literal["UNTESTED", "RETURNED"]
# A published state never gets new values, so an older client still stops here.
# SENT is on its way to another place, or used there. `sent_away` says so.
PUBLISHED: dict[str, SerialState] = {
    "UNTESTED": "HELD",
    "RETURNED": "DISCARDED",
    "SENT": "DISCARDED",
}


class ByoCheck(Model):
    """What staff confirmed by eye on the patient's own dialyzer."""

    serial_matches: Literal[True]
    model_matches: Literal[True]
    not_expired: Literal[True]


class KitComponent(Model):
    """An actual lot, in the item's base unit. A substitute names what it replaced."""

    line_id: UUID
    lot_id: UUID
    quantity: PositiveQuantity
    substituted_for: UUID | None = None
    substitution_reason: Reason | None = None

    @model_validator(mode="after")
    def explain_substitution(self) -> "KitComponent":
        if (self.substituted_for is None) != (self.substitution_reason is None):
            raise ValueError("A substitution needs the replaced item and a reason")
        return self


class Kit(Model):
    recipe_id: UUID
    components: Annotated[tuple[KitComponent, ...], Field(min_length=1, max_length=200)]

    @model_validator(mode="after")
    def distinct_lines(self) -> "Kit":
        if len({line.line_id for line in self.components}) != len(self.components):
            raise ValueError("Each component line needs its own identity")
        return self


class UseRequest(Model):
    """`serial_version` is the version last read for the scanned serial."""

    occurred_at: AwareDatetime
    serial: Serial
    serial_version: Annotated[int, Field(ge=0, lt=2**63)]
    capture: Literal["barcode", "manual"]
    capture_reason: Reason | None = None
    byo_check: ByoCheck | None = None
    kit: Kit

    @model_validator(mode="after")
    def explain_manual_capture(self) -> "UseRequest":
        if (self.capture == "manual") != (self.capture_reason is not None):
            raise ValueError("Only a manual capture has a reason, and it needs one")
        return self


class ReplacementRequest(Model):
    """A second dialyzer for the same session, after `reason` stopped the one before.

    `kit` lists only what was opened in addition, such as new tubing.
    """

    occurred_at: AwareDatetime
    serial: Serial
    serial_version: Annotated[int, Field(ge=0, lt=2**63)]
    capture: Literal["barcode", "manual"]
    capture_reason: Reason | None = None
    byo_check: ByoCheck | None = None
    reason: Reason
    kit: Kit | None = None
    replaces: Annotated[
        Serial | None,
        Field(
            description="The last dialyzer on record when somebody chose to replace it",
            exclude_if=lambda v: v is None,
        ),
    ] = None

    @model_validator(mode="after")
    def explain_manual_capture(self) -> "ReplacementRequest":
        if (self.capture == "manual") != (self.capture_reason is not None):
            raise ValueError("Only a manual capture has a reason, and it needs one")
        return self


class UsedComponent(Model):
    line_id: UUID
    lot_id: UUID
    lot_code: str
    item_id: UUID
    item_code: str
    base_unit: str
    quantity: PositiveQuantity
    substituted_for: UUID | None
    substitution_reason: str | None


class Movement(Model):
    """A signed change to one lot. Patient-owned dialyzers never appear here."""

    kind: Literal["issue", "use"]
    lot_id: UUID
    quantity: Signed


class Replacement(Model):
    """Another dialyzer of the same session, in the order of their use."""

    serial: str
    use_no: int
    max_uses: int
    ownership: ServiceDisposition
    capture: Literal["barcode", "manual"]
    reason: str
    occurred_at: datetime


class UseView(Model):
    """The first dialyzer of the session. The supplies count for all of them."""

    use_id: UUID
    session_id: UUID
    serial_id: UUID
    serial: str
    use_no: int
    max_uses: int
    ownership: ServiceDisposition
    capture: Literal["barcode", "manual"]
    verification: Literal["operator_lot", "byo_visual"]
    occurred_at: datetime
    recorded_at: datetime
    components: tuple[UsedComponent, ...]
    movements: tuple[Movement, ...]
    replacements: tuple[Replacement, ...] = ()


class UseResult(Model):
    receipt: CommandReceipt
    use: UseView
    session: SessionView


class SerialView(Model):
    """`patient_id` is null until the unit is associated with a patient."""

    serial_id: UUID
    serial: str
    owner: Literal["OPERATOR", "BYO"]
    state: SerialState
    version: int
    uses: int
    max_uses: int
    in_use: bool
    patient_id: UUID | None
    item_code: str | None
    lot_code: str | None
    expiry: date | None
    # Why the unit is HELD or DISCARDED, where that is known.
    detail: SerialDetail | None = None
    sent_away: bool = False


class LotView(Model):
    """`labelled` lots are consumed by scanning a serial, never as a component."""

    lot_id: UUID
    lot_code: str
    item_id: UUID
    item_code: str
    base_unit: str
    expiry: date | None
    labelled: bool


class LotList(Model):
    lots: tuple[LotView, ...]


class PlannedComponent(Model):
    line: int
    item_id: UUID
    item_code: str
    base_unit: str
    quantity: PositiveQuantity


class KitRecipe(Model):
    recipe_id: UUID
    code: str
    revision: int
    components: tuple[PlannedComponent, ...]


class KitList(Model):
    """Only the latest revision of each recipe."""

    kits: tuple[KitRecipe, ...]
