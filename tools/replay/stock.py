"""Replay synthetic daily stock counts into one line per count.

Run `python -m tools.replay.stock stock.jsonl bookings.jsonl
--value-threshold-inr 2000 > results.jsonl`. This reads files only. It has no
database, so no historical count can change stock.
"""

import argparse
import json
import sys
from collections import Counter
from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.stock.counts.rules import Prior, Reason, Variance, VariancePolicy, assess

# The history gives a cause for every difference and a cost for every count, so
# the other reasons of the live rules cannot appear.
LABELS: dict[Reason, str] = {
    "quantity": "quantity",
    "value": "value",
    "repeat_cause": "repeat",
}


def _exact(row: dict[str, Any]) -> str:
    return json.dumps(row, sort_keys=True)


def _rows(lines: Iterable[str], key: str) -> list[dict[str, Any]]:
    """Each row once. Two versions of one row conflict."""
    found: dict[str, dict[str, Any]] = {}
    for line in lines:
        if line.strip():
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(row[key], str):
                raise ValueError("Expected an object with a key")
            # As text, because Python takes 1, 1.0 and true for the same.
            if _exact(found.setdefault(row[key], row)) != _exact(row):
                raise ValueError("Two versions of one row conflict")
    return list(found.values())


def _whole(row: dict[str, Any], name: str) -> int:
    value = row[name]
    if type(value) is not int or value < 0:
        raise ValueError(f"Unclear {name}")
    return value


def _check_movements(
    counts: list[dict[str, Any]], bookings: list[dict[str, Any]]
) -> None:
    """The bookings are a second source for what was issued on each day.

    They name no item, so only one item of a site can explain what they used.
    """
    used: Counter[tuple[str, date]] = Counter()
    issued: Counter[tuple[str, date]] = Counter()
    kits: dict[str, str] = {}
    for row in bookings:
        used[row["site"], date.fromisoformat(row["date"])] += _whole(row, "kit_units")
    for row in counts:
        issued[row["site"], date.fromisoformat(row["date"])] += _whole(row, "issued")
        if row["issued"] and kits.setdefault(row["site"], row["item"]) != row["item"]:
            raise ValueError("Two items of a site were issued")
    if used.keys() - issued.keys():
        raise ValueError("A day with bookings has no count")
    counted = {
        (row["site"], date.fromisoformat(row["date"]))
        for row in counts
        if kits.get(row["site"]) in (None, row["item"])
    }
    if used.keys() - counted:
        raise ValueError("A day with bookings has no count of the kit")
    if any(issued[day] != used[day] for day in issued):
        raise ValueError("Issued stock differs from the bookings")


def replay(
    counts: Iterable[str], bookings: Iterable[str], value_threshold_inr: int
) -> list[dict[str, Any]]:
    policy = VariancePolicy(
        value_threshold_minor=value_threshold_inr * 100, currency="INR"
    )
    try:
        rows = _rows(counts, "count_id")
        if not rows:
            raise ValueError("No counts")
        _check_movements(rows, _rows(bookings, "booking_id"))
        last: dict[tuple[str, str], tuple[date, int]] = {}
        history: dict[tuple[str, str], list[Prior]] = {}
        results = []
        for row in sorted(rows, key=lambda row: date.fromisoformat(row["date"])):
            shelf, day = (row["site"], row["item"]), date.fromisoformat(row["date"])
            opening, counted = _whole(row, "opening"), _whole(row, "counted")
            before = last.get(shelf)
            if before and (before[0] == day or before[1] != opening):
                raise ValueError("A count is missing or repeated")
            last[shelf] = (day, counted)
            line = Variance(
                Decimal(opening + _whole(row, "receipts") - _whole(row, "issued")),
                Decimal(counted),
                _whole(row, "unit_cost_inr") * 100,
                row["cause"],
                day,
            )
            if line.delta and not (isinstance(line.cause, str) and line.cause.strip()):
                raise ValueError("A difference has no cause")
            earlier = history.setdefault(shelf, [])
            results.append(
                {
                    "count_id": row["count_id"],
                    "signed_variance": int(line.delta),
                    "triggers": [LABELS[r] for r in assess(line, earlier, policy)],
                }
            )
            if line.delta:
                earlier.append(Prior(day, line.cause))
        return sorted(results, key=lambda result: result["count_id"])
    except (KeyError, TypeError) as error:
        raise ValueError("Incomplete history") from error


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock", type=Path)
    parser.add_argument("bookings", type=Path)
    parser.add_argument("--value-threshold-inr", type=int, required=True)
    options = parser.parse_args()
    try:
        results = replay(
            options.stock.read_text(encoding="utf-8").splitlines(),
            options.bookings.read_text(encoding="utf-8").splitlines(),
            options.value_threshold_inr,
        )
    except (ValueError, OSError, RecursionError):
        print("Invalid stock history.", file=sys.stderr)
        return 1
    for result in results:
        print(json.dumps(result, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
