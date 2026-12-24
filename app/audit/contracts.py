"""Wire contract for the audit search, version 1."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from app.sessions.contracts import Model

CONTRACT_VERSION = "1.0.0"


class AuditRow(Model):
    """`object_ref` holds the identifiers in the path of a read, or the session of a
    command. A refused command is `unknown`, because its content was not kept."""

    recorded_at: datetime
    kind: Literal["read", "command"]
    person: UUID
    operation: str
    object_ref: str
    decision: Literal["allowed", "denied"]


class AuditPage(Model):
    """The newest first. Send `next` as `before` to go on. It is null at the end."""

    since: datetime
    until: datetime
    rows: tuple[AuditRow, ...]
    next: str | None
