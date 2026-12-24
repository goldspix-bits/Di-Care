"""Wire contract for expenses, version 1."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from app.sessions.contracts import CommandReceipt, Model, Reason

CONTRACT_VERSION = "1.0.0"

Verdict = Literal["approve", "return", "reject"]
# A bill or form number. Never a name or a free text.
Reference = Annotated[
    str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9/_.:-]{0,199}$", max_length=200)
]


class ExpenseFacts(Model):
    """What stands on the bill. `evidence_id` is its photo or file, sent before."""

    supplier: Annotated[str, Field(pattern=r"^\S(.{0,118}\S)?$", max_length=120)]
    billed_on: date
    asset_ref: Reference | None = None
    evidence_id: UUID | None = None


class ExpenseRequest(Model):
    """One bill. The amount is in the smallest unit, such as paise."""

    requested_at: AwareDatetime
    source_ref: Reference
    category: Literal["maintenance"]
    amount_minor: Annotated[int, Field(gt=0, le=10**15, strict=True)]
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    evidence_ref: Reference
    facts: ExpenseFacts | None = None


class ExpenseReversalRequest(Model):
    """The server takes the amount from the expense."""

    requested_at: AwareDatetime
    reason: Reason
    evidence_ref: Reference


class ExpenseDecisionRequest(Model):
    """Needs a proof for `finance.expense.decide` on `expense/{id}`."""

    decided_at: AwareDatetime
    verdict: Verdict
    reason: Reason
    proof_id: UUID


class ExpenseDecision(Model):
    decision_id: UUID
    verdict: Verdict
    reason: str
    decided_by: UUID
    acting_for: UUID | None
    decided_at: datetime


class ExpenseExport(Model):
    """`pending` also covers a lost answer. It is sent again under the same key."""

    line_id: UUID
    status: Literal["pending", "delayed", "accepted", "rejected", "reversed"]
    receiver_ref: str | None


class Expense(Model):
    """`reverses_id` names the expense that this one takes back."""

    expense_id: UUID
    revision: int
    source_ref: str
    category: Literal["maintenance"]
    amount_minor: int
    currency: str
    reason: str | None
    evidence_ref: str
    reverses_id: UUID | None
    state: Literal["open", "returned", "rejected", "approved"]
    requested_by: UUID
    requested_at: datetime
    decision: ExpenseDecision | None
    export: ExpenseExport | None


class ExpenseList(Model):
    expenses: tuple[Expense, ...]


class ExpenseResult(Model):
    receipt: CommandReceipt
    expense: Expense
