"""Read one file of a scheme. It is taken whole or not at all."""

import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from app.finance.scheme.policy import SchemeIntake

# Exactly these. A file with names or numbers of patients has other columns.
COLUMNS = (
    "scheme",
    "state",
    "entity_ref",
    "period_from",
    "period_to",
    "claim_ref",
    "service_date",
    "package_code",
    "amount",
    "currency",
    "official_status",
    "status_at",
)
MAX_ROWS = 5_000
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9/_.:-]{0,79}")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_AMOUNT = re.compile(r"(\d{1,11})(?:\.(\d{2}))?")


@dataclass(frozen=True)
class Wrong(Exception):
    reason: str
    line: int | None = None


@dataclass(frozen=True)
class Extract:
    period_from: date
    period_to: date
    rows: tuple[dict[str, Any], ...]


def _day(value: str) -> date:
    if not _DAY.fullmatch(value):
        raise ValueError
    return date.fromisoformat(value)


def _row(cells: dict[str, str]) -> dict[str, Any]:
    status, at = cells["official_status"], datetime.fromisoformat(cells["status_at"])
    amount = _AMOUNT.fullmatch(cells["amount"]) if cells["amount"] else None
    if (
        at.utcoffset() is None
        or not _WORD.fullmatch(cells["claim_ref"])
        or not _WORD.fullmatch(cells["package_code"])
        or not 1 <= len(status) <= 80
        or not status.isprintable()
        or (cells["amount"] and (amount is None or cells["currency"] != "INR"))
    ):
        raise ValueError
    return dict(
        claim_ref=cells["claim_ref"],
        service_date=_day(cells["service_date"]),
        package_code=cells["package_code"],
        # An empty amount means that the source does not say. It is never zero.
        amount_minor=int(amount[1]) * 100 + int(amount[2] or 0) if amount else None,
        official_status=status,
        status_at=at,
    )


def read_extract(content: bytes, intake: SchemeIntake) -> Extract:
    try:
        lines = list(csv.reader(io.StringIO(content.decode("utf-8-sig")), strict=True))
    except (UnicodeDecodeError, csv.Error):
        raise Wrong("not_a_csv_file") from None
    if not lines or tuple(lines[0]) != COLUMNS:
        raise Wrong("wrong_columns", 1)
    if len(lines) == 1:
        raise Wrong("no_rows")
    if len(lines) - 1 > MAX_ROWS:
        raise Wrong("too_many_rows")
    period: tuple[date, date] | None = None
    seen: set[str] = set()
    rows = []
    for number, values in enumerate(lines[1:], 2):
        if len(values) != len(COLUMNS):
            raise Wrong("wrong_columns", number)
        cells = dict(zip(COLUMNS, (value.strip() for value in values), strict=True))
        for name in ("scheme", "state", "entity_ref"):
            if cells[name] != getattr(intake, name):
                raise Wrong(f"wrong_{name.removesuffix('_ref')}", number)
        try:
            found = _day(cells["period_from"]), _day(cells["period_to"])
            row = _row(cells)
        except ValueError:
            raise Wrong("wrong_value", number) from None
        if found != (period or found) or found[0] > found[1]:
            raise Wrong("wrong_period", number)
        period = found
        if row["claim_ref"] in seen:
            raise Wrong("claim_twice", number)
        seen.add(row["claim_ref"])
        rows.append(row | {"line": number})
    assert period
    return Extract(*period, tuple(rows))
