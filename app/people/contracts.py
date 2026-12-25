"""Wire contract for people and their access, version 1."""

from datetime import datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from app.sessions.contracts import CommandReceipt, Model, Reason

CONTRACT_VERSION = "1.0.0"
LONGEST = timedelta(days=366)

Role = Literal[
    "capture",
    "technician",
    "stores",
    "billing",
    "release",
    "auditor",
    "warehouse",
    "checker",
    "approver",
    "manager",
    "medical",
    "admin",
]
# The identifier that the sign-in service gives the account, its `sub`.
Account = Annotated[str, Field(pattern=r"^[!-~]{1,255}$")]
PersonName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
]


class AccessRequest(Model):
    """Ask for access at the selected place. It does nothing until it is approved."""

    requested_at: AwareDatetime
    account: Account
    person_name: PersonName
    role: Role
    starts_at: AwareDatetime
    expires_at: AwareDatetime
    reason: Reason

    @model_validator(mode="after")
    def check_period(self) -> "AccessRequest":
        if not timedelta(0) < self.expires_at - self.starts_at <= LONGEST:
            raise ValueError("Access lasts at most 366 days")
        return self


class HeadOfficeRequest(Model):
    """Ask for the role `headoffice` here. It is approved like any other request."""

    requested_at: AwareDatetime
    account: Account
    person_name: PersonName
    starts_at: AwareDatetime
    expires_at: AwareDatetime
    reason: Reason

    @model_validator(mode="after")
    def check_period(self) -> "HeadOfficeRequest":
        if not timedelta(0) < self.expires_at - self.starts_at <= LONGEST:
            raise ValueError("Access lasts at most 366 days")
        return self


class AccessDecision(Model):
    """Needs a proof for `access.decide` on `access/{request_id}`."""

    decided_at: AwareDatetime
    verdict: Literal["approve", "reject"]
    reason: Reason
    proof_id: UUID


class AccessEnd(Model):
    ended_at: AwareDatetime
    reason: Reason


class OpenRequest(Model):
    request_id: UUID
    account: str
    person_name: str
    role: str
    starts_at: datetime
    expires_at: datetime
    reason: str
    requested_by: UUID
    requested_at: datetime


class Grant(Model):
    """`waiting` means that the relationship service has not confirmed it yet.
    `person_name` and `requested_by` are null if it was not requested here."""

    grant_id: UUID
    person: UUID
    account: str
    person_name: str | None
    role: str
    state: Literal["planned", "waiting", "active", "expired", "ended"]
    starts_at: datetime
    expires_at: datetime
    ended_at: datetime | None
    covers_for: UUID | None
    requested_by: UUID | None
    approved_by: UUID | None
    ended_by: UUID | None


class People(Model):
    """What works or waits comes first. `more` says that older grants are left out."""

    requests: tuple[OpenRequest, ...]
    grants: tuple[Grant, ...]
    more: bool


class AccessResult(Model):
    receipt: CommandReceipt
    # The request, or the grant that was ended. Both carry the same identifier.
    id: UUID
