"""Wire contract for claims and disputes, version 1."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from app.sessions.contracts import CommandReceipt, Model, SessionView
from app.stock.issue.contracts import UseView

CONTRACT_VERSION = "1.0.0"

Decision = Literal["accepted", "contested"]


class ClaimResult(Model):
    """`use` is the recorded use of an accepted claim. A contested claim is kept
    for review under `dispute_id`, and its unit is held."""

    receipt: CommandReceipt
    decision: Decision
    reason: str | None
    dispute_id: UUID | None
    use: UseView | None
    session: SessionView


class Claim(Model):
    claim_id: UUID
    session_id: UUID
    patient_id: UUID
    decision: Decision
    reason: str | None
    occurred_at: datetime
    received_at: datetime
    recorded_by: UUID


class Dispute(Model):
    """The claims in the order they were received. An accepted claim in an open
    dispute is itself in doubt."""

    dispute_id: UUID
    serial_id: UUID
    serial: str
    expected_version: int
    opened_at: datetime
    claims: tuple[Claim, ...]
    # The unit is out of use for good. The reports still compete.
    discarded: bool = False


class DisputeList(Model):
    """Open disputes, the oldest first."""

    disputes: tuple[Dispute, ...]
