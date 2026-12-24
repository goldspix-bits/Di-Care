"""Decide whether a serial and its kit may be used, without any storage.

The caller supplies current facts read under lock. A refusal means that nothing
may be written.
"""

from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from app.finance.contracts.pricing import ServiceDisposition
from app.sessions.lifecycle import Refused


@dataclass(frozen=True)
class Unit:
    """`patient` is the association on the label, or else from the first use."""

    owner: str
    state: str
    version: int
    max_uses: int
    uses: int
    patient: UUID | None
    expiry: date | None
    in_use: bool


@dataclass(frozen=True)
class Lot:
    item_id: UUID
    expiry: date | None
    labelled: bool


@dataclass(frozen=True)
class Component:
    line_id: UUID
    lot_id: UUID
    quantity: Decimal
    substituted_for: UUID | None = None
    substitution_reason: str | None = None


def check_unit(
    unit: Unit, *, patient: UUID, version: int, day: date, byo_checked: bool
) -> ServiceDisposition:
    byo = unit.owner == "BYO"

    def blocked(code: str, refresh: bool = False) -> Refused:
        return Refused(409, code, ("serial",), "after_refresh" if refresh else "never")

    # Reading again cannot fix these, so report them before a stale version.
    if unit.patient is not None and unit.patient != patient:
        raise blocked("wrong_patient")
    if unit.uses >= unit.max_uses:
        raise blocked("uses_exhausted")
    if unit.state == "UNTESTED" and not unit.in_use:
        raise blocked("release_missing")
    if unit.state == "UNTESTED":
        raise blocked("serial_in_use", refresh=True)
    if unit.state != "AVAILABLE":
        raise blocked("serial_unavailable")
    if unit.in_use:
        raise blocked("serial_in_use", refresh=True)
    if unit.version != version:
        raise blocked("serial_changed", refresh=True)
    if byo != byo_checked:
        code = "byo_check_required" if byo else "byo_check_not_applicable"
        raise Refused(422, code, ("byo_check",))
    if byo:
        # Patient stock has no lot here. Staff confirm its expiry by eye.
        return ServiceDisposition.BYO
    if unit.expiry is None:
        raise blocked("lot_expiry_unknown")
    if unit.expiry < day:
        raise blocked("lot_expired")
    return ServiceDisposition.REPEAT if unit.uses else ServiceDisposition.FIRST


def check_kit(
    components: Sequence[Component],
    lots: Mapping[UUID, Lot],
    planned: Set[UUID],
    day: date,
) -> None:
    for index, line in enumerate(components):
        field = (f"kit.components.{index}",)
        lot = lots.get(line.lot_id)
        if lot is None:
            raise Refused(422, "unknown_lot", field)
        if lot.labelled:
            raise Refused(422, "serial_required", field)
        if lot.expiry is not None and lot.expiry < day:
            raise Refused(409, "lot_expired", field)
        if line.substituted_for is None:
            if lot.item_id not in planned:
                raise Refused(422, "substitution_required", field)
        elif line.substituted_for not in planned or line.substituted_for == lot.item_id:
            raise Refused(422, "invalid_substitution", field)
