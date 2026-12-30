"""Wire contract for stock adjustments, version 1."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from app.sessions.contracts import CommandReceipt, Model, Reason

CONTRACT_VERSION = "1.0.0"

Verdict = Literal["approve", "return", "reject"]
# Where the evidence is, such as a form number. Never a name or a free text.
EvidenceRef = Annotated[
    str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9/_.:-]{0,199}$", max_length=200)
]


class AdjustmentRequest(Model):
    """The server takes the quantity from the case. Nobody can send another one."""

    requested_at: AwareDatetime
    cause: Reason
    evidence_ref: EvidenceRef


class ReversalRequest(Model):
    requested_at: AwareDatetime
    cause: Reason
    evidence_ref: EvidenceRef


class DecisionRequest(Model):
    """Needs a proof for `stock.adjustment.decide` on `adjustment/{id}`."""

    decided_at: AwareDatetime
    verdict: Verdict
    reason: Reason
    proof_id: UUID


class Decision(Model):
    decision_id: UUID
    verdict: Verdict
    reason: str
    decided_by: UUID
    acting_for: UUID | None
    decided_at: datetime


class Adjustment(Model):
    """`movement_id` is set once it is posted. `reverses_id` names what it takes back."""

    adjustment_id: UUID
    case_id: UUID
    revision: int
    lot_id: UUID
    delta: str
    cause: str
    evidence_ref: str
    reverses_id: UUID | None
    state: Literal["open", "returned", "rejected", "posted"]
    requested_by: UUID
    requested_at: datetime
    decision: Decision | None
    movement_id: UUID | None
    count_id: UUID | None = Field(
        default=None, description="The count that found the difference"
    )
    item_code: str | None = None
    lot_code: str | None = None
    base_unit: str | None = None


class AdjustmentList(Model):
    adjustments: tuple[Adjustment, ...]


class AdjustmentResult(Model):
    receipt: CommandReceipt
    adjustment: Adjustment
