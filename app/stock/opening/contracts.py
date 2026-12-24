"""Wire contract for the signed count of a centre's first stock, version 1."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from app.sessions.contracts import CommandReceipt, Model, Reason
from app.stock.receiving.contracts import ReceiptLine, ReceivedLine

CONTRACT_VERSION = "1.0.0"
SOURCE = "Opening count"


class OpeningCountRequest(Model):
    """Everything on the shelf, by item, lot and expiry, with the labels put on it."""

    counted_at: AwareDatetime
    lines: Annotated[tuple[ReceivedLine, ...], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def distinct_labels(self) -> "OpeningCountRequest":
        labels = [serial for line in self.lines for serial in line.serials]
        if len(set(labels)) != len(labels):
            raise ValueError("Each label is used once")
        return self


class OpeningSignature(Model):
    """`return` sends the count back. The warehouse then enters a new one."""

    signed_at: AwareDatetime
    verdict: Literal["sign", "return"]
    reason: Reason
    proof_id: UUID


class OpeningPost(Model):
    posted_at: AwareDatetime


class OpeningCount(Model):
    count_id: UUID
    state: Literal["open", "signed", "returned", "in_stock"]
    counted_by: UUID
    recorded_at: datetime
    signed_by: UUID | None
    signed_at: datetime | None
    reason: str | None
    lines: tuple[ReceiptLine, ...]


class OpeningCounts(Model):
    """The newest first."""

    counts: tuple[OpeningCount, ...]


class OpeningResult(Model):
    receipt: CommandReceipt
    count: OpeningCount
