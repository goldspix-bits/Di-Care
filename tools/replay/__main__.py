"""Replay one synthetic history through billing, stock and weekly rules.

Run `python -m tools.replay INPUT OUTPUT --value-threshold-inr 2000`. INPUT holds
bookings.jsonl, rates.jsonl and stock.jsonl and nothing else, so answers cannot
get in by mistake. OUTPUT must not exist. It appears complete or not at all.
"""

import argparse
import json
import shutil
import sys
import tempfile
from collections import Counter
from collections.abc import Sequence
from hashlib import sha256
from pathlib import Path
from typing import Any

from app.reporting.metrics.rules import DEFINITION_VERSION
from app.reporting.summary.pdf import Line, render
from tools.replay import billing, stock, weekly

INPUTS = ("bookings.jsonl", "rates.jsonl", "stock.jsonl")
Results = dict[str, list[dict[str, Any]]]


class Refusal(ValueError):
    """Its message is ours and holds nothing from the input."""


def _read(source: Path) -> dict[str, bytes]:
    if not source.is_dir() or sorted(p.name for p in source.iterdir()) != sorted(
        INPUTS
    ):
        raise Refusal("The input folder must hold only the three input files")
    return {name: (source / name).read_bytes() for name in INPUTS}


def _replay(data: dict[str, bytes], threshold: int) -> Results:
    bookings, rates, counts = (data[n].decode("utf-8").splitlines() for n in INPUTS)
    return {
        "billing": billing.replay(bookings, rates),
        "stock": stock.replay(counts, bookings, threshold),
        "weekly": list(weekly.replay(bookings)),
    }


def _totals(results: Results) -> dict[str, dict[str, int]]:
    triggers = Counter(t for row in results["stock"] for t in row["triggers"])
    return {
        "billing": {
            "decisions": len(results["billing"]),
            **dict(sorted(Counter(r["decision"] for r in results["billing"]).items())),
        },
        "stock": {
            "counts": len(results["stock"]),
            "with_difference": sum(r["signed_variance"] != 0 for r in results["stock"]),
            **dict(sorted(triggers.items())),
        },
        "weekly": {
            "site_weeks": len(results["weekly"]),
            "eligible": sum(r["eligible"] for r in results["weekly"]),
            "verified": sum(r["verified"] for r in results["weekly"]),
        },
    }


def _describe(report: dict[str, Any], weeks: Sequence[dict[str, Any]]) -> list[Line]:
    totals = report["totals"]
    lines = [
        Line("Replay of a synthetic history", "title"),
        Line("It shows how the rules decide. It is no evidence about a real centre."),
        Line(f"Metric definition {report['metric_definition']}"),
        Line(f"Billing decisions: {totals['billing']['decisions']}", "heading"),
    ]
    lines += [
        Line(f"{name}: {n}") for name, n in totals["billing"].items()
        if name != "decisions"
    ]  # fmt: skip
    lines += [
        Line(f"Stock counts: {totals['stock']['counts']}", "heading"),
        Line(f"With a difference: {totals['stock']['with_difference']}"),
    ]
    lines += [
        Line(f"Trigger {name}: {totals['stock'][name]}")
        for name in ("quantity", "value", "repeat")
        if name in totals["stock"]
    ]
    lines.append(Line(f"Site weeks: {totals['weekly']['site_weeks']}", "heading"))
    lines += [
        Line(
            f"{row['site']}, week of {row['week_of']}: "
            f"{row['verified']} of {row['eligible']} verified"
        )
        for row in weeks
    ]
    lines.append(Line("Files, SHA-256", "heading"))
    lines += [
        Line(f"{name} {digest}")
        for part in ("inputs", "results")
        for name, digest in report[part].items()
    ]
    return lines


def drive(source: Path, output: Path, threshold: int) -> dict[str, Any]:
    if output.exists():
        raise Refusal("The output folder already exists")
    data = _read(source)
    results = _replay(data, threshold)
    files = {
        f"{name}.jsonl": "".join(
            json.dumps(row, separators=(",", ":")) + "\n" for row in rows
        ).encode()
        for name, rows in results.items()
    }
    report = {
        "metric_definition": DEFINITION_VERSION,
        "value_threshold_inr": threshold,
        "inputs": {name: sha256(body).hexdigest() for name, body in data.items()},
        "results": {name: sha256(body).hexdigest() for name, body in files.items()},
        "totals": _totals(results),
    }
    files["report.json"] = (json.dumps(report, indent=2) + "\n").encode()
    files["report.pdf"] = render(
        "Replay of a synthetic history", _describe(report, results["weekly"])
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".replay-", dir=output.parent))
    try:
        for name, body in files.items():
            (work / name).write_bytes(body)
        work.rename(output)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    return report


def main() -> int:
    parser = argparse.ArgumentParser(prog="tools.replay", description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--value-threshold-inr", type=int, required=True)
    given = parser.parse_args()
    try:
        report = drive(given.source, given.output, given.value_threshold_inr)
    except (ValueError, OSError, RecursionError) as error:
        # Other messages can repeat a value, and a row can refer to a person.
        known = error if isinstance(error, Refusal) else "unclear input"
        print(f"No result: {known}", file=sys.stderr)
        return 1
    print(json.dumps(report["totals"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
