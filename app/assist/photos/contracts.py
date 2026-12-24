"""Wire contract for proposals from photos, version 1."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from app.assist.gateway import MAX_LENGTH
from app.sessions.contracts import CommandReceipt, Model

CONTRACT_VERSION = "1.0.0"
PhotoKind = Literal["label", "meter", "receipt", "stock_count", "supplier_document"]
Text = Annotated[str, Field(min_length=1, max_length=MAX_LENGTH)]


class ProposedField(Model):
    """`value` is null when the picture does not say. That is never zero."""

    name: str
    value: str | None
    confidence: float | None


class ConfirmedField(Model):
    name: str
    value: str | None
    changed: bool


class PhotoReview(Model):
    decision: Literal["accepted", "corrected", "rejected"]
    fields: tuple[ConfirmedField, ...]
    session_id: UUID | None
    reviewed_by: UUID
    reviewed_at: datetime


class PhotoReading(Model):
    """A proposal. Nothing uses it before a person confirms each field."""

    photo_id: UUID
    kind: PhotoKind
    origin: Literal["page", "bot", "evidence"]
    model: str
    schema_version: int
    outcome: Literal["proposed", "unreadable", "unavailable"]
    fields: tuple[ProposedField, ...]
    read_at: datetime
    review: PhotoReview | None


class PhotoResult(Model):
    receipt: CommandReceipt
    photo: PhotoReading


class PhotoList(Model):
    """`stand_in` means that only made-up pictures can be read here."""

    route: Literal["off", "stand_in"]
    photos: tuple[PhotoReading, ...]


class EvidenceReadRequest(Model):
    requested_at: AwareDatetime
    evidence_id: UUID


class PhotoReviewRequest(Model):
    """The values as the person confirmed them. Null means that it is not there."""

    reviewed_at: AwareDatetime
    decision: Literal["confirmed", "rejected"]
    fields: dict[str, Text | None] = {}
    session_id: UUID | None = None
