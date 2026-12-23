from decimal import Decimal
from uuid import UUID

import pytest

from app.centre.guard.service import Readiness
from app.centre.handover.contracts import LoopReadiness, Resource
from app.centre.handover.rules import Stock, compare, gaps, kits

TUBING, SALINE = UUID(int=1), UUID(int=2)
KIT = {TUBING: Decimal(1), SALINE: Decimal("0.5")}
READY = compare(1, 1)


def stock(quantity: str, complete: bool = True) -> Stock:
    return Stock(Decimal(quantity), complete)


def loop(readiness: Readiness) -> LoopReadiness:
    return LoopReadiness(loop_id=UUID(int=9), version=1, readiness=readiness)


@pytest.mark.parametrize(
    ("need", "have", "complete", "status", "short"),
    [
        (18, 18, True, "ready", 0),
        (18, 17, True, "short", 1),
        (18, 0, True, "short", 18),
        (0, 0, True, "ready", 0),
        # Enough for certain, whatever else there may be.
        (18, 18, False, "ready", 0),
        # Too few for certain, but more may be there.
        (18, 17, False, "unknown", 0),
        (18, None, True, "unknown", 0),
        (None, 17, True, "unknown", 0),
    ],
)
def test_unknown_is_neither_ready_nor_short(
    need: int | None, have: int | None, complete: bool, status: str, short: int
) -> None:
    found = compare(need, have, complete)
    assert (found.status, found.short) == (status, short)


@pytest.mark.parametrize(
    ("tubing", "saline", "expected"),
    [
        (stock("16"), stock("40"), (16, True)),
        (stock("16"), stock("7.9"), (15, True)),
        (stock("16.999999"), stock("40"), (16, True)),
        # The unknown item is not the one that runs out.
        (stock("16"), stock("40", False), (16, True)),
        (stock("16", False), stock("40"), (16, False)),
        # Both run out together, and one of them is certain.
        (stock("16"), stock("8", False), (16, True)),
        (stock("0"), stock("0"), (0, True)),
    ],
)
def test_the_scarcest_component_decides(
    tubing: Stock, saline: Stock, expected: tuple[int, bool]
) -> None:
    assert kits(KIT, {TUBING: tubing, SALINE: saline}) == expected


def test_an_item_without_a_lot_is_unknown() -> None:
    assert kits(KIT, {TUBING: stock("16")}) == (0, False)
    assert kits({}, {}) == (None, False)


@pytest.mark.parametrize(
    ("bookings", "stations", "kit", "staff", "loops", "missing", "expected"),
    [
        (18, READY, READY, READY, [loop("released")], [], ()),
        (18, compare(18, 17), compare(18, 16), READY, [loop("released")], [],
         ("stations_short", "kits_short")),
        (18, READY, compare(18, None), compare(None, None), [], [],
         ("kits_unknown", "staff_unknown")),
        (18, READY, READY, compare(6, 5), [loop("held"), loop("stale")], ["tds"],
         ("staff_short", "release_blocked", "release_unknown", "readings_missing")),
        (18, READY, READY, READY, [loop("unknown")], [], ("release_unknown",)),
        # Without a roster, nobody can say that kits are missing.
        (None, compare(None, 17), compare(None, 16), READY, [], [],
         ("roster_missing",)),
    ],
)  # fmt: skip
def test_each_gap_has_its_own_name(
    bookings: int | None,
    stations: Resource,
    kit: Resource,
    staff: Resource,
    loops: list[LoopReadiness],
    missing: list[str],
    expected: tuple[str, ...],
) -> None:
    assert gaps(bookings, stations, kit, staff, loops, missing) == expected
