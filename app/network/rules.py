"""Add up days to weeks, months and all centres, and put actions in order.

No storage. A sum never hides a centre: `centres` says how many had bookings.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, fields
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import get_args

from app.network.contracts import Action, ActionKind, Figures, Money, Period, Used

# More than 95 of 100 delivered sessions need a scan of each dialyzer.
SCAN_TARGET = 95
WEEKS = 9
MONTHS = 6
_SAFETY = {
    "loop_held",
    "fault_late",
    "follow_up_late",
    "follow_up_missing",
    "reading_missing",
}
_MONEY = {
    "invoice_late",
    "invoice_differs",
    "stock_late",
    "expense_waits",
    "stock_correction_waits",
}
# Who acts when no task names a person.
ROLES: dict[ActionKind, str] = {
    "loop_held": "release",
    "reading_missing": "technician",
    "invoice_late": "billing",
    "invoice_differs": "billing",
    "expense_waits": "approver",
    "stock_correction_waits": "checker",
    "scans_low": "manager",
    "follow_up_missing": "manager",
}
_ORDER = {kind: n for n, kind in enumerate(get_args(ActionKind))}
_CASH = (
    "expected_minor",
    "invoiced_minor",
    "late_minor",
    "under_minor",
    "over_minor",
    "expenses_minor",
)


@dataclass
class Tally:
    booked: int = 0
    delivered: int = 0
    missed: int = 0
    cancelled: int = 0
    scanned: int = 0
    unrecorded: int = 0
    station_days: int = 0
    fault_hours: Decimal = Decimal(0)
    billing_matched: int = 0
    billing_differs: int = 0
    billing_late: int = 0
    billing_unknown: int = 0
    # (currency, column) and (kind, unit).
    money: defaultdict[tuple[str, str], int] = field(
        default_factory=lambda: defaultdict(int)
    )
    used: defaultdict[tuple[str, str], Decimal] = field(
        default_factory=lambda: defaultdict(Decimal)
    )

    def add(self, other: "Tally") -> None:
        for one in fields(self):
            if one.name in ("money", "used"):
                mine = getattr(self, one.name)
                for key, value in getattr(other, one.name).items():
                    mine[key] += value
            else:
                total = getattr(self, one.name) + getattr(other, one.name)
                setattr(self, one.name, total)


def figures(tallies: Iterable[Tally], sites: int | None = None) -> Figures:
    """Each tally is one centre. A total says how many `sites` have a booking."""
    total, centres = Tally(), 0
    for tally in tallies:
        total.add(tally)
        centres += tally.booked > 0
    centres = centres if sites is None else sites
    plain = {
        one.name: getattr(total, one.name)
        for one in fields(total)
        if one.name not in ("money", "used", "fault_hours")
    }
    return Figures(
        **plain,
        centres=centres,
        fault_hours=round(total.fault_hours, 1),
        money=tuple(
            Money(currency=c, **{name: total.money.get((c, name), 0) for name in _CASH})
            for c in sorted({currency for currency, _ in total.money})
        ),
        used=tuple(
            Used(kind=kind, unit=unit, amount=round(amount, 1))
            for (kind, unit), amount in sorted(total.used.items())
        ),
    )


def weeks(today: date) -> tuple[Period, ...]:
    monday = today - timedelta(days=today.weekday())
    starts = [monday - timedelta(days=7 * n) for n in reversed(range(WEEKS))]
    return tuple(
        Period(start=s, end=s + timedelta(days=6), complete=s < monday) for s in starts
    )


def months(today: date) -> tuple[Period, ...]:
    found: list[Period] = []
    start = today.replace(day=1)
    end = (start + timedelta(days=31)).replace(day=1) - timedelta(days=1)
    for n in range(MONTHS):
        found.append(Period(start=start, end=end, complete=n > 0))
        end = start - timedelta(days=1)
        start = end.replace(day=1)
    return tuple(reversed(found))


def gather(days: dict[date, Tally], periods: Sequence[Period]) -> list[Tally]:
    found = []
    for period in periods:
        total = Tally()
        for day, tally in days.items():
            if period.start <= day <= period.end:
                total.add(tally)
        found.append(total)
    return found


def percent(tally: Tally) -> Decimal | None:
    if not tally.delivered:
        return None
    return round(Decimal(100 * tally.scanned) / tally.delivered, 1)


def low(tally: Tally) -> bool:
    """Compare the counts, so that 95.04 percent is not rounded to a failure."""
    return 0 < tally.delivered and 100 * tally.scanned <= SCAN_TARGET * tally.delivered


def priority(kind: ActionKind) -> str:
    return (
        "safety" if kind in _SAFETY else "money" if kind in _MONEY else "routine"
    )  # fmt: skip


def in_order(actions: Iterable[Action]) -> tuple[Action, ...]:
    """Safety, then money, then the rest. Within one kind: the longest wait first."""
    rank = {"safety": 0, "money": 1, "routine": 2}
    never = datetime.max.replace(tzinfo=UTC)
    return tuple(
        sorted(
            actions,
            key=lambda a: (
                rank[a.priority],
                _ORDER[a.kind],
                a.due_at or never,
                a.percent if a.percent is not None else Decimal(0),
                -a.count,
                str(a.site_id),
            ),
        )
    )
