"""Wire contract for the files of a public scheme, version 1."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from app.sessions.contracts import CommandReceipt, Model

CONTRACT_VERSION = "1.0.0"


class SchemeFile(Model):
    """One upload. A duplicate names the first import, a rejected file says why."""

    import_id: UUID
    source: str
    checksum: str | None
    outcome: Literal["imported", "duplicate", "rejected"]
    reason: str | None
    line: int | None
    row_count: int | None
    period_from: date | None
    period_to: date | None
    dataset_id: UUID | None
    uploaded_by: UUID
    uploaded_at: datetime


class SchemeScope(Model):
    """The only files that this place takes."""

    source: str
    scheme: str
    state: str
    entity_ref: str


class SchemeFiles(Model):
    accepts: SchemeScope
    columns: tuple[str, ...]
    files: tuple[SchemeFile, ...]


class SchemeRow(Model):
    """As the source gave it. The status is official only at `status_at`."""

    line: int
    claim_ref: str
    service_date: date
    package_code: str
    amount_minor: int | None
    official_status: str
    status_at: datetime


class SchemeRows(Model):
    file: SchemeFile
    rows: tuple[SchemeRow, ...]


class SchemeResult(Model):
    receipt: CommandReceipt
    file: SchemeFile
