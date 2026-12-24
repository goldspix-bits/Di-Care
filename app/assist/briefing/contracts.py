"""Wire contract for texts about weekly reports, version 1."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime

from app.sessions.contracts import CommandReceipt, Model, Reason

CONTRACT_VERSION = "1.0.0"


class BriefingFact(Model):
    fact_id: str
    text: str
    source: str
    window: str
    fresh: bool


class BriefingSentence(Model):
    """`hypothesis` marks a guess. No reviewed case establishes it."""

    text: str
    facts: tuple[str, ...]
    hypothesis: bool


class BriefingDecision(Model):
    verdict: Literal["approve", "reject"]
    reason: str
    decided_by: UUID
    decided_at: datetime


class Briefing(Model):
    """Without sentences the weekly report stands alone, as it always can."""

    briefing_id: UUID
    digest_id: UUID
    model: str
    outcome: Literal["drafted", "refused", "unavailable"]
    facts: tuple[BriefingFact, ...]
    sentences: tuple[BriefingSentence, ...]
    drafted_at: datetime
    decision: BriefingDecision | None


class BriefingView(Model):
    """The newest text. Whoever may not decide only sees an approved one."""

    briefing: Briefing | None


class BriefingRequest(Model):
    requested_at: AwareDatetime


class BriefingDecisionRequest(Model):
    decided_at: AwareDatetime
    verdict: Literal["approve", "reject"]
    reason: Reason


class BriefingResult(Model):
    receipt: CommandReceipt
    briefing: Briefing
