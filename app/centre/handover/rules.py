"""Compare what a shift needs with what is there, without any storage."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from app.centre.handover.contracts import Gap, LoopReadiness, Resource


@dataclass(frozen=True)
class Stock:
    """What this shift can use of one item. `complete` is false if a lot is unknown."""

    quantity: Decimal
    complete: bool


def compare(need: int | None, have: int | None, complete: bool = True) -> Resource:
    """With an incomplete count, `have` is the least that is there."""
    if need is None or have is None:
        return Resource(status="unknown", need=need, have=have, short=0)
    if have >= need:
        return Resource(status="ready", need=need, have=have, short=0)
    if not complete:
        return Resource(status="unknown", need=need, have=None, short=0)
    return Resource(status="short", need=need, have=have, short=need - have)


def kits(
    recipe: Mapping[UUID, Decimal], stock: Mapping[UUID, Stock]
) -> tuple[int | None, bool]:
    """Whole kits that the scarcest component allows, and whether that is certain."""
    if not recipe:
        return None, False
    nothing = Stock(Decimal(0), False)
    parts = [
        (int(found.quantity // each), found.complete)
        for found, each in ((stock.get(i, nothing), q) for i, q in recipe.items())
    ]
    fewest = min(count for count, _ in parts)
    # A known component that runs out first settles it.
    return fewest, any(count == fewest and complete for count, complete in parts)


def gaps(
    bookings: int | None,
    stations: Resource,
    kit: Resource,
    staff: Resource,
    loops: Sequence[LoopReadiness],
    missing_readings: Iterable[object],
) -> tuple[Gap, ...]:
    found: list[Gap] = []
    if bookings is None:
        found.append("roster_missing")
    if stations.status == "short":
        found.append("stations_short")
    if bookings is not None:
        if kit.status == "short":
            found.append("kits_short")
        elif kit.status == "unknown":
            found.append("kits_unknown")
    if staff.status == "short":
        found.append("staff_short")
    elif staff.status == "unknown":
        found.append("staff_unknown")
    states = {loop.readiness for loop in loops}
    if "held" in states:
        found.append("release_blocked")
    if states & {"unknown", "stale"}:
        found.append("release_unknown")
    if any(True for _ in missing_readings):
        found.append("readings_missing")
    return tuple(found)
