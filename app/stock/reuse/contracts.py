"""Wire contract for the reuse and the discard of dialyzers, version 1."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from app.sessions.contracts import CommandReceipt, Model, Reason
from app.stock.issue.contracts import SerialView

CONTRACT_VERSION = "1.0.0"

# Where the evidence is, such as a form number. Never a name or a free text.
EvidenceRef = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9/_.:-]{0,199}$")]


class ReusePolicyRequest(Model):
    """Ask for reuse of one item, or of the patients' own dialyzers without `item_id`."""

    requested_at: AwareDatetime
    item_id: UUID | None
    max_uses: Annotated[int, Field(ge=2, le=50)]
    min_volume_pct: Annotated[int, Field(ge=80, le=100)] = 80
    evidence_ref: EvidenceRef
    reason: Reason


class ReuseDecision(Model):
    """Needs a proof for `reuse.decide` on `reuse/{policy_id}`."""

    decided_at: AwareDatetime
    verdict: Literal["approve", "reject"]
    reason: Reason
    proof_id: UUID


class ReuseEnd(Model):
    ended_at: AwareDatetime
    reason: Reason


class ReusePolicy(Model):
    """`replaced` was approved, and a later approval for the same item took its place."""

    policy_id: UUID
    item_id: UUID | None
    item_code: str | None
    max_uses: int
    min_volume_pct: int
    evidence_ref: str
    reason: str
    state: Literal["open", "in_force", "rejected", "ended", "replaced"]
    requested_by: UUID
    requested_at: datetime
    decided_by: UUID | None
    decided_at: datetime | None


class DialyzerItem(Model):
    item_id: UUID
    code: str


class ReusePolicies(Model):
    """The newest 100. `items` have labelled units, so a policy can name them."""

    policies: tuple[ReusePolicy, ...]
    items: tuple[DialyzerItem, ...]


class ReleaseTest(Model):
    """What was seen after the cleaning. The server decides whether that passes."""

    tested_at: AwareDatetime
    volume_pct: Annotated[int, Field(ge=0, le=100)]
    leak_passed: bool
    disinfectant_clear: bool
    label_readable: bool
    evidence_ref: EvidenceRef


class DiscardRequest(Model):
    discarded_at: AwareDatetime
    reason: Reason


class PolicyResult(Model):
    receipt: CommandReceipt
    policy: ReusePolicy


class DialyzerResult(Model):
    receipt: CommandReceipt
    serial: SerialView


class DialyzerCheck(Model):
    """Whether this unit fits this booking now. It reserves nothing and records nothing
    about the unit. `problem` has the code with which its use would be refused."""

    serial: SerialView
    problem: str | None
    day: date
