"""Replay synthetic booking history into one billing decision per delivery.

Run `python -m tools.replay.billing bookings.jsonl rates.jsonl > billing.jsonl`.
This reads files only. It has no database and no stock or money effect.
"""

import argparse
import json
import sys
from collections.abc import Iterable, Iterator
from datetime import date
from pathlib import Path
from typing import Any

from app.finance.comparison.rules import (
    Delivered,
    Expected,
    Invoice,
    Reason,
    compare,
)

DELIVERED = {"completed", "shortened"}
OUTCOMES = DELIVERED | {"cancelled", "missed"}
SERVICES = {"FIRST", "REPEAT", "BYO"}
# This history names the invoiced service but never an amount.
NOT_RECORDED: set[Reason] = {"missing_amount", "missing_currency"}

Rates = dict[tuple[str, str, str], list[tuple[date, int]]]


def _rows(lines: Iterable[str]) -> Iterator[dict[str, Any]]:
    for line in lines:
        if line.strip():
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError("Expected an object")
            yield row


def _name(value: object) -> str:
    """Two unknown places or payers are not the same one."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing name")
    return value


def _rates(lines: Iterable[str]) -> Rates:
    found: Rates = {}
    for row in _rows(lines):
        amount = row["amount_inr"]
        if type(amount) is not int or amount < 0 or row["service"] not in SERVICES:
            raise ValueError("Unclear rate")
        key = (_name(row["site"]), _name(row["payer"]), row["service"])
        found.setdefault(key, []).append(
            (date.fromisoformat(row["valid_from"]), amount)
        )
    return found


def _price(rates: Rates, key: tuple[str, str, str], day: date) -> int | None:
    """The latest rate in force. Two for one date are ambiguous, so neither."""
    in_force = [r for r in rates.get(key, []) if r[0] <= day]
    latest = [amount for start, amount in in_force if start == max(in_force)[0]]
    return latest[0] if len(latest) == 1 else None


def _service(row: dict[str, Any]) -> str:
    uses = row["use_number"]
    if type(uses) is not int or uses < 1:
        raise ValueError("Unclear use")
    if row["ownership"] == "patient":
        return "BYO"
    if row["ownership"] != "operator":
        raise ValueError("Unclear ownership")
    return "FIRST" if uses == 1 else "REPEAT"


def _decide(row: dict[str, Any], rates: Rates) -> dict[str, Any]:
    day, service = date.fromisoformat(row["date"]), _service(row)
    billed, due = row["invoiced_service"], row["invoice_due"]
    if billed not in SERVICES | {None} or type(due) is not bool:
        raise ValueError("Unclear invoice")
    known = isinstance(row["site"], str) and isinstance(row["payer"], str)
    price = _price(rates, (row["site"], row["payer"], service), day) if known else None
    outcome = compare(
        Delivered("delivered", day, service),
        day,
        Expected(service, 0, price, None if price is None else "INR"),
        [] if billed is None else [Invoice(day, billed, None, None, billed)],
    )
    if price is None or set(outcome.reasons) - NOT_RECORDED:
        decision = "review"
    elif billed is not None:
        decision = "aligned"
    else:
        # The history says whether the invoice was due. It gives no due date.
        decision = "overdue" if due else "pending"
    return {
        "booking_id": row["booking_id"],
        "service": service,
        "decision": decision,
        "illustrative_rate_inr": price,
    }


def replay(bookings: Iterable[str], rates: Iterable[str]) -> list[dict[str, Any]]:
    try:
        prices = _rates(rates)
        found: dict[str, dict[str, Any]] = {}
        for row in _rows(bookings):
            if row["outcome"] not in OUTCOMES:
                raise ValueError("Unknown outcome")
            # As text, because Python takes 1, 1.0 and true for the same.
            first = found.setdefault(row["booking_id"], row)
            if json.dumps(first, sort_keys=True) != json.dumps(row, sort_keys=True):
                raise ValueError("Two versions of one booking conflict")
        return [
            _decide(row, prices)
            for _, row in sorted(found.items())
            if row["outcome"] in DELIVERED
        ]
    except (KeyError, TypeError) as error:
        raise ValueError("Incomplete history") from error


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bookings", type=Path)
    parser.add_argument("rates", type=Path)
    options = parser.parse_args()
    try:
        results = replay(
            options.bookings.read_text(encoding="utf-8").splitlines(),
            options.rates.read_text(encoding="utf-8").splitlines(),
        )
    except (ValueError, OSError, RecursionError):
        print("Invalid billing history.", file=sys.stderr)
        return 1
    for result in results:
        print(json.dumps(result, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
