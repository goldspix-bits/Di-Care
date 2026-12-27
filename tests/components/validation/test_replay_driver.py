"""Check every exported figure with SQL on the raw rows, apart from the replays."""

import json
import re
import sqlite3
import subprocess
import sys
from collections import Counter
from itertools import product
from pathlib import Path
from typing import Any

import pytest

FILES = ("billing.jsonl", "stock.jsonl", "weekly.jsonl", "report.json", "report.pdf")


def history() -> dict[str, list[dict[str, Any]]]:
    """Two weeks at two sites, with every kind of outcome, bill and difference."""
    bookings: list[dict[str, Any]] = []
    stock: list[dict[str, Any]] = []
    outcomes = ("completed", "shortened", "missed", "cancelled", "completed")
    bills: tuple[str | None, ...] = ("FIRST", None, None, None, "FIRST")
    for site, start in (("S1", 100), ("S2", 60)):
        opening = start
        for day in range(5, 17):
            date = f"2026-01-{day:02}"
            kits = 0
            for n, (outcome, bill) in enumerate(zip(outcomes, bills, strict=True)):
                delivered = outcome in ("completed", "shortened")
                used = int(delivered or (outcome == "cancelled" and day % 2 == 0))
                kits += used
                bookings.append(
                    dict(
                        booking_id=f"{site}-{day}-{n}", site=site, date=date,
                        outcome=outcome, payer="P", ownership="operator",
                        use_number=1 + n // 4 if delivered else None,
                        capture=("manual" if day % 5 == 0 else "barcode")
                        if delivered else None,
                        invoiced_service=bill, invoice_due=delivered and bill is None,
                        kit_units=used,
                    )
                )  # fmt: skip
            delta = (0, -1, 6, 0, -5)[day % 5]
            counted = opening + 10 - kits + delta
            stock.append(
                dict(
                    count_id=f"{site}-{date}", site=site, item="KIT", date=date,
                    opening=opening, receipts=10, issued=kits, counted=counted,
                    unit_cost_inr=450, cause="waste" if delta else None,
                )
            )  # fmt: skip
            opening = counted
    rates = [
        dict(site=site, payer="P", service=service, valid_from="2026-01-01",
             amount_inr=amount)
        for site in ("S1", "S2")
        for service, amount in (("FIRST", 1500), ("REPEAT", 1200))
    ]  # fmt: skip
    return {"bookings": bookings, "stock": stock, "rates": rates}


def write(folder: Path, rows: dict[str, list[dict[str, Any]]]) -> Path:
    folder.mkdir()
    for name, found in rows.items():
        text = "".join(json.dumps(row) + "\n" for row in found)
        (folder / f"{name}.jsonl").write_text(text, encoding="utf-8")
    return folder


def drive(source: Path, output: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "tools.replay", str(source), str(output),
         "--value-threshold-inr", "2000"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip


def rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def query(source: Path, sql: str) -> list[tuple[Any, ...]]:
    db = sqlite3.connect(":memory:")
    for name in ("bookings", "stock"):
        found = rows(source / f"{name}.jsonl")
        names = list(found[0])
        db.execute(f"CREATE TABLE {name} ({', '.join(names)})")
        marks = ", ".join("?" for _ in names)
        db.executemany(
            f"INSERT INTO {name} VALUES ({marks})",
            [tuple(row[n] for n in names) for row in found],
        )
    return db.execute(sql).fetchall()


DELIVERED = "outcome IN ('completed', 'shortened')"
BILLING = f"""
    SELECT booking_id, CASE WHEN use_number = 1 THEN 'FIRST' ELSE 'REPEAT' END,
           CASE WHEN invoiced_service IS NULL THEN 'overdue'
                WHEN invoiced_service = CASE WHEN use_number = 1 THEN 'FIRST'
                     ELSE 'REPEAT' END THEN 'aligned' ELSE 'review' END,
           CASE WHEN use_number = 1 THEN 1500 ELSE 1200 END
    FROM bookings WHERE {DELIVERED} ORDER BY 1"""
STOCK = """
    WITH line AS (SELECT *, counted - opening - receipts + issued AS delta FROM stock)
    SELECT count_id, delta, abs(delta) > 5, delta <> 0 AND abs(delta * 450) >= 2000,
           delta <> 0 AND EXISTS (SELECT 1 FROM line p WHERE p.site = line.site
               AND p.cause = line.cause AND p.delta <> 0 AND p.date < line.date
               AND julianday(line.date) - julianday(p.date) <= 28)
    FROM line ORDER BY 1"""
WEEKLY = f"""
    SELECT site, date(date, '-6 days', 'weekday 1'), sum({DELIVERED}),
           sum({DELIVERED} AND capture = 'barcode')
    FROM bookings GROUP BY 1, 2 ORDER BY 1, 2"""


def test_every_export_equals_an_independent_query(tmp_path: Path) -> None:
    source = write(tmp_path / "in", history())
    done = drive(source, tmp_path / "out")
    assert done.returncode == 0, done.stderr
    out = tmp_path / "out"
    assert sorted(p.name for p in out.iterdir()) == sorted(FILES)

    billing = [tuple(row.values()) for row in rows(out / "billing.jsonl")]
    assert billing == query(source, BILLING) and len(billing) == 72
    assert {row[2] for row in billing} == {"aligned", "review", "overdue"}
    stock = [
        (r["count_id"], r["signed_variance"],
         *(int(t in r["triggers"]) for t in ("quantity", "value", "repeat")))
        for r in rows(out / "stock.jsonl")
    ]  # fmt: skip
    assert stock == query(source, STOCK) and len(stock) == 24
    weekly = [tuple(row.values()) for row in rows(out / "weekly.jsonl")]
    assert weekly == query(source, WEEKLY) and len(weekly) == 4

    # The document says the same, read back from its own bytes.
    printed = "\n".join(
        line.decode("cp1252")
        for line in re.findall(rb"\((.*)\) Tj", (out / "report.pdf").read_bytes())
    )
    for expected in (
        f"Billing decisions: {len(billing)}",
        *(f"{name}: {n}" for name, n in Counter(r[2] for r in billing).items()),
        "Stock counts: 24",
        f"With a difference: {sum(row[1] != 0 for row in stock)}",
        *(f"{site}, week of {week}: {verified} of {eligible} verified"
          for site, week, eligible, verified in weekly),
    ):  # fmt: skip
        assert expected in printed.splitlines(), expected
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    # Every total again from the raw rows, in both documents.
    triggers = {
        name: sum(row[n] for row in query(source, STOCK))
        for n, name in ((2, "quantity"), (3, "value"), (4, "repeat"))
    }
    assert all(triggers.values())
    raw = query(source, WEEKLY)
    assert report["totals"] == {
        "billing": {
            "decisions": 72,
            **Counter(row[2] for row in query(source, BILLING)),
        },
        "stock": {
            "counts": 24,
            "with_difference": sum(row[1] != 0 for row in query(source, STOCK)),
            **triggers,
        },
        "weekly": {
            "site_weeks": len(raw),
            "eligible": sum(row[2] for row in raw),
            "verified": sum(row[3] for row in raw),
        },
    }
    for name, count in triggers.items():
        assert f"Trigger {name}: {count}" in printed.splitlines()
    assert f"Site weeks: {len(raw)}" in printed.splitlines()
    assert report["inputs"].keys() == {"bookings.jsonl", "rates.jsonl", "stock.jsonl"}


def test_the_same_input_gives_the_same_bytes(tmp_path: Path) -> None:
    source = write(tmp_path / "in", history())
    for name in ("a", "b"):
        assert drive(source, tmp_path / name).returncode == 0
    for name in FILES:
        first, second = ((tmp_path / d / name).read_bytes() for d in ("a", "b"))
        assert first == second, name


@pytest.mark.parametrize("extra", ["answers", "answers.jsonl", "notes.txt"])
def test_a_folder_with_anything_else_is_refused(tmp_path: Path, extra: str) -> None:
    source = write(tmp_path / "in", history())
    (source / extra).mkdir()
    done = drive(source, tmp_path / "out")
    assert done.returncode == 1 and not (tmp_path / "out").exists()
    assert "only the three input files" in done.stderr


@pytest.mark.parametrize(
    ("name", "damage"),
    [
        *product(("bookings", "stock", "rates"), ("missing file", "broken line")),
        # A missing rate is no damage. It gives a review.
        *product(("bookings", "stock"), ("missing line",)),
    ],
)
def test_nothing_is_written_from_damaged_input(
    tmp_path: Path, name: str, damage: str
) -> None:
    source = write(tmp_path / "in", history())
    path = source / f"{name}.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    if damage == "missing file":
        path.unlink()
    elif damage == "missing line":
        # The first row consumed a kit, and the second count follows on the first.
        path.write_text("\n".join(lines[1:]), encoding="utf-8")
    else:
        path.write_text("\n".join([*lines, "{"]), encoding="utf-8")
    done = drive(source, tmp_path / "out")
    assert done.returncode == 1 and not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    ("name", "column"),
    [("bookings", "date"), ("bookings", "outcome"), ("stock", "date"),
     ("stock", "counted"), ("rates", "valid_from"), ("rates", "amount_inr")],
)  # fmt: skip
def test_a_misplaced_value_never_reaches_the_output(
    tmp_path: Path, name: str, column: str
) -> None:
    given = history()
    given[name][0][column] = "PATIENT-SYN-77"
    done = drive(write(tmp_path / "in", given), tmp_path / "out")
    assert done.returncode == 1 and not (tmp_path / "out").exists()
    assert "PATIENT" not in done.stderr + done.stdout
    assert "unclear input" in done.stderr


def test_an_earlier_result_is_never_overwritten(tmp_path: Path) -> None:
    source = write(tmp_path / "in", history())
    (tmp_path / "out").mkdir()
    done = drive(source, tmp_path / "out")
    assert done.returncode == 1 and list((tmp_path / "out").iterdir()) == []
