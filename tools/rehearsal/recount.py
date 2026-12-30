"""Work out the replayed figures again with SQL on the raw rows.

This shares no rule with the replay, so an error there cannot confirm itself.
"""

import json
import sqlite3
from collections import Counter
from hashlib import sha256
from pathlib import Path
from typing import Any

EXPORTS = ("billing.jsonl", "stock.jsonl", "weekly.jsonl")
FILES = {*EXPORTS, "report.json", "report.pdf"}
_COLUMNS = {
    "bookings": "booking_id site date outcome payer ownership use_number capture"
    " invoiced_service invoice_due",
    "rates": "site payer service valid_from amount_inr",
    "stock": "count_id site item date opening receipts issued counted unit_cost_inr"
    " cause",
}
_BILLING = """
    WITH care AS (
        SELECT DISTINCT *, CASE WHEN ownership = 'patient' THEN 'BYO'
            WHEN use_number = 1 THEN 'FIRST' ELSE 'REPEAT' END AS service
        FROM bookings WHERE outcome IN ('completed', 'shortened')),
    priced AS (
        SELECT c.*, (
            -- Two rates from one day say nothing, so the price is unknown.
            SELECT CASE WHEN count(*) = 1 THEN max(r.amount_inr) END FROM rates r
            WHERE r.site = c.site AND r.payer = c.payer AND r.service = c.service
              AND r.valid_from = (
                SELECT max(n.valid_from) FROM rates n
                WHERE n.site = c.site AND n.payer = c.payer
                  AND n.service = c.service AND n.valid_from <= c.date)) AS price
        FROM care c)
    SELECT booking_id, service, CASE
        WHEN price IS NULL OR invoiced_service <> service THEN 'review'
        WHEN invoiced_service IS NOT NULL THEN 'aligned'
        WHEN invoice_due THEN 'overdue' ELSE 'pending' END, price
    FROM priced ORDER BY booking_id"""
_STOCK = """
    WITH line AS (
        SELECT DISTINCT *, counted - opening - receipts + issued AS delta FROM stock)
    SELECT count_id, delta, abs(delta) > 5,
        delta <> 0 AND unit_cost_inr > 0 AND abs(delta) * unit_cost_inr >= :threshold,
        delta <> 0 AND EXISTS (
            SELECT 1 FROM line p WHERE p.site = line.site AND p.item = line.item
              AND p.cause = line.cause AND p.delta <> 0 AND p.date < line.date
              AND julianday(line.date) - julianday(p.date) <= 28)
    FROM line ORDER BY count_id"""
_WEEKLY = """
    WITH booking AS (SELECT DISTINCT * FROM bookings)
    SELECT site, date(date, '-6 days', 'weekday 1') AS week,
        sum(outcome IN ('completed', 'shortened')),
        sum(outcome IN ('completed', 'shortened') AND coalesce(capture = 'barcode', 0))
    FROM booking GROUP BY site, week ORDER BY site, week"""


class Mismatch(Exception):
    """Names the file that is wrong, and never repeats a row."""


def _rows(path: Path) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _cell(value: object) -> object:
    """A session with several serials counts as scanned only if each one was."""
    if isinstance(value, list):
        return "barcode" if value and set(value) == {"barcode"} else None
    return value


def _load(source: Path) -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    for table, columns in _COLUMNS.items():
        names = columns.split()
        db.execute(f"CREATE TABLE {table} ({', '.join(names)})")
        db.executemany(
            f"INSERT INTO {table} VALUES ({', '.join('?' for _ in names)})",
            [[_cell(row.get(n)) for n in names] for row in _rows(source / f"{table}.jsonl")],
        )  # fmt: skip
    return db


def digests(folder: Path) -> dict[str, str]:
    return {
        path.name: sha256(path.read_bytes()).hexdigest()
        for path in sorted(folder.iterdir())
    }


def recount(
    source: Path, results: Path, inputs: dict[str, str], threshold: int
) -> dict[str, int]:
    """Check every export, every total and every hash. Return the rows of each."""
    files = digests(results)
    if files.keys() != FILES:
        raise Mismatch("The replay left other files than the five expected ones")
    report = json.loads((results / "report.json").read_text(encoding="utf-8"))
    if report["inputs"] != inputs or report["value_threshold_inr"] != threshold:
        raise Mismatch("The report is about other inputs or another limit")
    if report["results"] != {name: files[name] for name in EXPORTS}:
        raise Mismatch("The report names other results than the files hold")
    db = _load(source)
    billing = db.execute(_BILLING).fetchall()
    stock = db.execute(_STOCK, {"threshold": threshold}).fetchall()
    weekly = db.execute(_WEEKLY).fetchall()
    names = ("quantity", "value", "repeat")
    expected: dict[str, list[dict[str, Any]]] = {
        "billing.jsonl": [
            dict(booking_id=i, service=s, decision=d, illustrative_rate_inr=p)
            for i, s, d, p in billing
        ],
        "stock.jsonl": [
            dict(
                count_id=i,
                signed_variance=delta,
                triggers=[n for n, on in zip(names, flags, strict=True) if on],
            )
            for i, delta, *flags in stock
        ],
        "weekly.jsonl": [
            dict(site=s, week_of=w, eligible=e, verified=v) for s, w, e, v in weekly
        ],
    }
    for name, rows in expected.items():
        if _rows(results / name) != rows:
            raise Mismatch(f"{name} differs from an independent count")
    totals = {
        "billing": {"decisions": len(billing), **Counter(row[2] for row in billing)},
        "stock": {
            "counts": len(stock),
            "with_difference": sum(row[1] != 0 for row in stock),
            **Counter(
                name for row in expected["stock.jsonl"] for name in row["triggers"]
            ),
        },
        "weekly": {
            "site_weeks": len(weekly),
            "eligible": sum(row[2] for row in weekly),
            "verified": sum(row[3] for row in weekly),
        },
    }
    if report["totals"] != totals:
        raise Mismatch("The totals of the report differ from an independent count")
    return {name.removesuffix(".jsonl"): len(rows) for name, rows in expected.items()}
