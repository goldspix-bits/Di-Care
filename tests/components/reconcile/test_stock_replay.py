import json
import subprocess
import sys
from typing import Any

import pytest

from tools.replay.stock import replay

LIMIT = 2000


def count(day: int, opening: int, counted: int, **change: Any) -> dict[str, Any]:
    date = f"2026-01-{day:02}"
    return {
        "count_id": f"S1-{date}", "site": "S1", "item": "KIT", "date": date,
        "opening": opening, "receipts": 0, "issued": 0, "counted": counted,
        "unit_cost_inr": 1, "cause": None if counted == opening else "waste",
        "window": "ignored", **change,
    }  # fmt: skip


def visit(name: str, day: int, kits: int, site: str = "S1") -> dict[str, Any]:
    return {
        "booking_id": name, "site": site, "date": f"2026-01-{day:02}",
        "kit_units": kits, "payer": "ignored",
    }  # fmt: skip


def run(counts: list[Any], visits: list[Any], limit: int = LIMIT) -> list[Any]:
    lines = [[json.dumps(row) for row in rows] for rows in (counts, visits)]
    return list(replay(lines[0], lines[1], limit))


def triggers(*counts: dict[str, Any], limit: int = LIMIT) -> list[list[str]]:
    return [row["triggers"] for row in run(list(counts), [], limit)]


def test_a_difference_is_counted_less_the_movements() -> None:
    short = count(5, 180, 230, receipts=72, issued=12, unit_cost_inr=450, cause="count")
    # The order of the lines does not matter, and one line may come twice.
    lines = [count(6, 230, 230), short, short]
    assert run(lines, [visit("a", 5, 1), visit("b", 5, 11), visit("c", 6, 0)]) == [
        {
            "count_id": "S1-2026-01-05",
            "signed_variance": -10,
            "triggers": ["quantity", "value"],
        },
        {"count_id": "S1-2026-01-06", "signed_variance": 0, "triggers": []},
    ]


@pytest.mark.parametrize("sign", [1, -1])
def test_quantity_and_value_have_their_own_limits(sign: int) -> None:
    def alone(units: int, cost: int) -> list[str]:
        return triggers(count(5, 100, 100 + sign * units, unit_cost_inr=cost))[0]

    # A cheap item, so that the value does not hide the quantity.
    assert (alone(5, 1), alone(6, 1)) == ([], ["quantity"])
    assert (alone(1, 1999), alone(1, 2000)) == ([], ["value"])


def test_the_same_cause_repeats_within_28_days() -> None:
    first = count(1, 100, 99)
    assert triggers(first, count(29, 99, 98)) == [[], ["repeat"]]
    assert triggers(first, count(30, 99, 98)) == [[], []]
    assert triggers(first, count(2, 99, 98, cause="transfer")) == [[], []]
    other = count(2, 99, 98, site="S2", count_id="S2")
    assert triggers(first, other) == [[], []]
    other = count(2, 99, 98, item="LINE", count_id="S1-L")
    assert triggers(first, other) == [[], []]


@pytest.mark.parametrize(
    ("counts", "visits"),
    [
        # A day is missing: in the chain of counts, or only in the bookings.
        ([count(5, 100, 99), count(7, 98, 98)], []),
        ([count(5, 100, 100)], [visit("a", 6, 0)]),
        # The kits used do not add up to the kits issued.
        ([count(5, 100, 99, issued=1)], []),
        ([count(5, 100, 98, issued=2)], [visit("a", 5, 1)]),
        ([count(5, 100, 99, issued=1)], [visit("a", 5, 1, "S2")]),
        # Another item cannot stand in for the kit, whose count is missing.
        (
            [
                count(5, 100, 99, issued=1),
                count(6, 50, 49, issued=1, item="LINE", count_id="S1-L"),
            ],
            [visit("a", 5, 1), visit("b", 6, 1)],
        ),
        (
            [
                count(5, 100, 99, issued=1),
                count(6, 50, 50, item="LINE", count_id="S1-L"),
            ],
            [visit("a", 5, 1), visit("b", 6, 0)],
        ),
        # Python takes these for equal, in whatever order they come.
        ([count(5, 1, 1), count(5, 1, True)], []),
        ([count(5, 1, True), count(5, 1, 1)], []),
        ([count(5, 1, 1), count(5, 1, 1.0)], []),
        # Two unknown causes are not the same cause.
        ([count(5, 100, 99, cause="")], []),
        ([count(5, 100, 99, cause="  ")], []),
        # Two versions, or two counts for one day.
        ([count(5, 100, 100), count(5, 100, 99)], []),
        ([count(5, 100, 100), count(5, 100, 100, count_id="again")], []),
        ([count(5, 100, 100)], [visit("a", 5, 0), visit("a", 5, 1)]),
        # Nothing is guessed.
        ([count(5, 100, 99, cause=None)], []),
        ([count(5, 100, 99, unit_cost_inr=None)], []),
        ([count(5, 100, 99, unit_cost_inr=-1)], []),
        ([count(5, 100, 99.5)], []),
        ([count(5, 100, True)], []),
        ([count(5, 100, 100, receipts=-1, issued=-1)], []),
        ([count(5, 100, 100, date="soon")], []),
        ([{"count_id": "x"}], []),
        ([[]], []),
        ([], []),
    ],
)
def test_unclear_history_is_refused(counts: list[Any], visits: list[Any]) -> None:
    with pytest.raises(ValueError):
        run(counts, visits)


def test_the_command_writes_nothing_when_a_line_is_missing(tmp_path: Any) -> None:
    def command(*days: int) -> subprocess.CompletedProcess[str]:
        stock, bookings = tmp_path / "stock.jsonl", tmp_path / "bookings.jsonl"
        stock.write_text("\n".join(json.dumps(count(d, 100, 100)) for d in days))
        bookings.write_text("\n".join(json.dumps(visit(str(d), d, 0)) for d in (5, 6)))
        return subprocess.run(
            [sys.executable, "-m", "tools.replay.stock", str(stock), str(bookings),
             "--value-threshold-inr", "2000"],
            capture_output=True, text=True, check=False,
        )  # fmt: skip

    good, bad = command(5, 6), command(5)
    assert good.returncode == 0 and len(good.stdout.splitlines()) == 2
    assert (bad.returncode, bad.stdout) == (1, "")
    assert bad.stderr == "Invalid stock history.\n"
