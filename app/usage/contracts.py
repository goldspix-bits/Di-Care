"""Wire contract for the reports about this installation, version 1."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from app.sessions.contracts import CommandReceipt, Model
from app.usage.policy import DeploymentType

CONTRACT_VERSION = "1.0.0"


class UsageReport(Model):
    """Everything that one report contains. Nothing else is ever sent."""

    schema_version: Literal[1] = 1
    deployment_id: UUID
    deployment_type: DeploymentType
    release: str
    event: Literal["install", "upgrade", "week"]
    # Only in the report of a week, which starts on a Monday in UTC.
    week_start: date | None = None
    scan_used: bool | None = None


class UsageChoice(Model):
    choice: int
    reporting: bool
    source: Literal["screen", "configuration"]
    # Whether somebody of your own organisation chose it.
    own: bool
    made_at: datetime


class SentReport(Model):
    report: UsageReport
    made_at: datetime
    sent_at: datetime | None
    # Reports that waited when reporting was switched off. They were never sent.
    cleared_at: datetime | None


class UsageView(Model):
    # Without a destination, this release sends nothing.
    destination: str | None
    # Without a choice, nothing is sent.
    choice: UsageChoice | None
    # The configuration says off. The screen cannot change that.
    off_by_configuration: bool
    preview: tuple[UsageReport, ...]
    choices: tuple[UsageChoice, ...]
    reports: tuple[SentReport, ...]


class UsageDecision(Model):
    """`seen` is the number of the latest choice that was shown, or 0 without one."""

    chosen_at: AwareDatetime
    reporting: bool
    seen: Annotated[int, Field(ge=0)]


class UsageResult(Model):
    receipt: CommandReceipt
