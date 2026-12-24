"""Deterministic, read-only parsing and classification of roster CSV v1."""

import csv
import io
import json
import re
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from uuid import UUID

from app.patients.keys import SEALED

COLUMNS = (
    "source_booking_id",
    "site_code",
    "service_date",
    "shift_code",
    "patient_ref",
    "booked_service",
    "payer_code",
)
MAX_BYTES = 1024 * 1024
MAX_ROWS = 5000


class PreviewError(ValueError):
    pass


@dataclass(frozen=True)
class BookingKey:
    operator_id: UUID
    site_id: UUID
    entity_id: UUID | None
    source: str
    source_booking_id: str


@dataclass(frozen=True)
class ImportContext:
    operator_id: UUID
    site_id: UUID
    entity_id: UUID | None
    site_code: str
    source: str

    def key(self, source_booking_id: str) -> BookingKey:
        return BookingKey(
            self.operator_id,
            self.site_id,
            self.entity_id,
            self.source,
            source_booking_id,
        )


@dataclass(frozen=True)
class Booking:
    line: int
    key: BookingKey
    service_date: date
    shift_code: str
    patient_ref: str
    booked_service: str
    payer_code: str

    @property
    def fingerprint(self) -> str:
        fields = (
            self.service_date.isoformat(),
            self.shift_code,
            self.patient_ref,
            self.booked_service,
            self.payer_code,
        )
        return sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class RowError:
    line: int
    code: str
    field: str | None = None


@dataclass(frozen=True)
class Preview:
    source: str
    checksum: str
    expected: int
    accepted: tuple[Booking, ...]
    duplicates: tuple[int, ...]
    rejected: tuple[RowError, ...]


def parse_csv(
    context: ImportContext, content: bytes, checksum: str | None = None
) -> tuple[str, int, list[Booking], list[RowError]]:
    if len(content) > MAX_BYTES:
        raise PreviewError("file_too_large")
    actual = sha256(content).hexdigest()
    if checksum is not None:
        if re.fullmatch("[a-fA-F0-9]{64}", checksum) is None:
            raise PreviewError("invalid_checksum")
        if checksum.lower() != actual:
            raise PreviewError("checksum_mismatch")

    rows: list[Booking] = []
    errors: list[RowError] = []
    expected = 0
    try:
        reader = csv.reader(
            io.StringIO(content.decode("utf-8-sig"), newline=""), strict=True
        )
        if tuple(next(reader, ())) != COLUMNS:
            raise PreviewError("invalid_header")
        while True:
            line = reader.line_num + 1
            fields = next(reader, None)
            if fields is None:
                break
            expected += 1
            if expected > MAX_ROWS:
                raise PreviewError("too_many_rows")
            if len(fields) != len(COLUMNS):
                errors.append(RowError(line, "invalid_column_count"))
                continue
            values = [value.strip() for value in fields]
            invalid = [
                RowError(line, "invalid_field", field)
                for field, value in zip(COLUMNS, values, strict=True)
                if not value
                or len(value) > 128
                or any(ord(char) < 32 for char in value)
                or value.startswith(SEALED)
            ]
            if invalid:
                errors.extend(invalid)
                continue
            source_id, site, service_date, shift, patient, service, payer = values
            if site != context.site_code:
                errors.append(RowError(line, "wrong_site", "site_code"))
                continue
            try:
                if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", service_date) is None:
                    raise ValueError
                day = date.fromisoformat(service_date)
            except ValueError:
                errors.append(RowError(line, "invalid_service_date", "service_date"))
                continue
            rows.append(
                Booking(
                    line, context.key(source_id), day, shift, patient, service, payer
                )
            )
    except (UnicodeDecodeError, csv.Error) as exc:
        raise PreviewError("invalid_csv") from exc
    if not expected:
        raise PreviewError("empty_roster")
    return actual, expected, rows, errors


def preview_csv(
    context: ImportContext,
    content: bytes,
    checksum: str | None = None,
    existing: Mapping[str, str] | None = None,
) -> Preview:
    actual, expected, rows, errors = parse_csv(context, content, checksum)
    return classify(
        context, actual, expected, rows, errors, {} if existing is None else existing
    )


def classify(
    context: ImportContext,
    checksum: str,
    expected: int,
    rows: list[Booking],
    errors: list[RowError],
    existing: Mapping[str, str],
    mark: Callable[[str], str] = str,
) -> Preview:
    """`mark` gives a fingerprint as `existing` has it."""
    by_id: dict[str, list[Booking]] = defaultdict(list)
    for row in rows:
        by_id[row.key.source_booking_id].append(row)
    accepted: list[Booking] = []
    duplicates: list[int] = []
    rejected = errors.copy()
    for source_id, matches in by_id.items():
        fingerprints = {mark(row.fingerprint) for row in matches}
        if source_id in existing:
            fingerprints.add(existing[source_id])
        if len(fingerprints) > 1:
            rejected.extend(
                RowError(row.line, "conflicting_duplicate", "source_booking_id")
                for row in matches
            )
        elif source_id in existing:
            duplicates.extend(row.line for row in matches)
        else:
            accepted.append(matches[0])
            duplicates.extend(row.line for row in matches[1:])
    return Preview(
        context.source,
        checksum,
        expected,
        tuple(accepted),
        tuple(sorted(duplicates)),
        tuple(sorted(rejected, key=lambda error: error.line)),
    )
