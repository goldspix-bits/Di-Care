"""Replay synthetic booking history into one observation per site and week.

Run `python -m tools.replay.weekly < bookings.jsonl > weekly.jsonl`.
"""

import json
import sys
from collections.abc import Iterable, Iterator
from datetime import date
from typing import Any

from app.reporting.metrics.rules import DELIVERED, Session, monday, summarise

OUTCOMES = DELIVERED | {"cancelled", "missed"}
CAPTURES = {"barcode", "manual", "ocr_confirmed"}


def _captures(value: object) -> tuple[str, ...]:
    """One capture, a list with one for each serial used, or none."""
    items = [] if value is None else value if isinstance(value, list) else [value]
    if any(item not in CAPTURES for item in items):
        raise ValueError("Unknown capture")
    return tuple(items)


def replay(lines: Iterable[str]) -> Iterator[dict[str, Any]]:
    seen: dict[tuple[str, str], object] = {}
    weeks: dict[tuple[str, date], list[Session]] = {}
    for line in lines:
        if not line.strip():
            continue
        row = json.loads(line)
        try:
            booking, site, outcome = row["booking_id"], row["site"], row["outcome"]
            week = monday(date.fromisoformat(row["date"]))
            captures = _captures(row.get("capture"))
        except (KeyError, TypeError, AttributeError) as error:
            raise ValueError("Incomplete booking") from error
        if outcome not in OUTCOMES or not booking or not site:
            raise ValueError("Incomplete booking")
        facts = (site, row["date"], outcome, captures)
        if seen.setdefault((site, booking), facts) != facts:
            raise ValueError("Two versions of one booking conflict")
        sessions = weeks.setdefault((site, week), [])
        if outcome in DELIVERED:
            sessions.append(Session(booking, captures))
    for (site, week), sessions in sorted(weeks.items()):
        verified = summarise(sessions, roster=True)[0]
        yield {
            "site": site,
            "week_of": week.isoformat(),
            "eligible": verified.denominator,
            "verified": verified.numerator,
        }


def main() -> int:
    try:
        results = list(replay(sys.stdin))
    except (ValueError, RecursionError):
        print("Invalid booking history.", file=sys.stderr)
        return 1
    for result in results:
        print(json.dumps(result, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
