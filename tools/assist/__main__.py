"""Compare what a reading service says with what the pictures hold.

python -m tools.assist PACK --split tuning > report.json

PACK is a folder with pictures and `cases.ndjson`. No product data is read or
written. The report names no file and no value.
"""

import argparse
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any, get_args

from app.assist.gateway import (
    FIELDS,
    Kind,
    Reader,
    StandIn,
    Unavailable,
    Unreadable,
    propose,
)


@dataclass(frozen=True)
class Case:
    """`fields` is what a person sees. Null means that the picture does not say."""

    split: str
    kind: Kind
    content: bytes
    fields: dict[str, str | None]


def load(folder: Path, split: str) -> list[Case]:
    """Only the asked split is opened, so a sealed one stays sealed."""
    cases = []
    root = folder.resolve()
    for line in (root / "cases.ndjson").read_text(encoding="utf-8").splitlines():
        row: Any = json.loads(line)
        if row["split"] != split:
            continue
        if row["kind"] not in get_args(Kind) or set(row["fields"]) != set(
            FIELDS[row["kind"]]
        ):
            raise ValueError("A case has another form")
        picture = (root / row["file"]).resolve()
        if not picture.is_relative_to(root):
            raise ValueError("A picture lies outside the pack")
        cases.append(Case(split, row["kind"], picture.read_bytes(), row["fields"]))
    if not cases:
        raise ValueError("This split has no case")
    return cases


def measure(reader: Reader, cases: Iterable[Case]) -> dict[str, Any]:
    """A wrong value is worse than none, so the two are counted apart."""
    outcomes: dict[str, Counter[str]] = defaultdict(Counter)
    fields: dict[str, Counter[str]] = defaultdict(Counter)
    times = []
    for case in cases:
        started = perf_counter()
        try:
            found = propose(reader, case.kind, case.content)
            outcomes[case.kind]["read"] += 1
        except Unreadable:
            found = {}
            outcomes[case.kind]["unreadable"] += 1
        except Unavailable:
            found = {}
            outcomes[case.kind]["unavailable"] += 1
        times.append((perf_counter() - started) * 1000)
        for name, truth in case.fields.items():
            said = found[name].value if name in found else None
            result = (
                ("absent_right" if truth is None else "right")
                if said == truth
                else "left_out"
                if said is None
                else "invented"
                if truth is None
                else "wrong"
            )
            fields[f"{case.kind}.{name}"][result] += 1
    times.sort()
    return {
        "model": reader.model,
        "cases": len(times),
        "pictures": {kind: dict(count) for kind, count in sorted(outcomes.items())},
        "fields": {name: dict(count) for name, count in sorted(fields.items())},
        "median_ms": round(times[len(times) // 2], 1),
        "slowest_ms": round(times[-1], 1),
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.assist")
    parser.add_argument("pack", type=Path)
    parser.add_argument("--split", required=True)
    given = parser.parse_args()
    try:
        report = measure(StandIn(), load(given.pack, given.split))
    except (OSError, ValueError, KeyError, TypeError):
        print("The pack could not be used.", file=sys.stderr)
        return 1
    print(json.dumps({"split": given.split, **report}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
