"""Wire contract for the files of bills, version 1."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from app.sessions.contracts import CommandReceipt, Model

CONTRACT_VERSION = "1.0.0"
MediaType = Literal["image/jpeg", "image/png", "image/webp", "application/pdf"]


class EvidenceFile(Model):
    """`seen_before` names an earlier upload of the same file at this place."""

    evidence_id: UUID
    media_type: MediaType
    size: int
    uploaded_by: UUID
    uploaded_at: datetime
    seen_before: UUID | None


class EvidenceResult(Model):
    receipt: CommandReceipt
    evidence: EvidenceFile


class ExpenseDetail(Model):
    """What stands on the bill. `similar` are other expenses that look like this one:
    the same file, or the same supplier and amount within ten days."""

    expense_id: UUID
    supplier: str
    billed_on: date
    asset_ref: str | None
    evidence_id: UUID | None
    evidence_type: MediaType | None
    similar: tuple[UUID, ...]


class ExpenseDetails(Model):
    details: tuple[ExpenseDetail, ...]
