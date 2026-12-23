"""Wire contract for faults and returns, version 1."""

from datetime import datetime
from uuid import UUID

from pydantic import AwareDatetime

from app.sessions.contracts import CommandReceipt, Model, Reason

CONTRACT_VERSION = "1.0.0"


class FaultRequest(Model):
    """Name the station if the fault takes one out of use. New sessions stop there.

    `owner_id` is the person who gets it back in service, and `due_at` when.
    """

    observed_at: AwareDatetime
    station_id: UUID | None = None
    reason: Reason
    owner_id: UUID
    due_at: AwareDatetime


class FaultResult(Model):
    receipt: CommandReceipt
    fault_id: UUID


class ReturnRequest(Model):
    returned_at: AwareDatetime


class Fault(Model):
    fault_id: UUID
    asset_id: UUID
    station_id: UUID | None
    reason: str
    owner_id: UUID
    due_at: datetime
    opened_at: datetime


class FaultList(Model):
    """Every open fault in the scope, the first one due first."""

    faults: tuple[Fault, ...]
