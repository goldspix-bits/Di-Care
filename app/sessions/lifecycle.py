"""Session states and the transitions between them, without any storage."""

from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal

Retry = Literal["never", "after_refresh", "later"]

# A caller's clock may run slightly ahead of the database clock.
CLOCK_TOLERANCE = timedelta(minutes=5)


class State(StrEnum):
    DRAFT = "draft"
    STARTED = "started"
    COMPLETED = "completed"
    SHORTENED = "shortened"
    CANCELLED = "cancelled"
    MISSED = "missed"


class Refused(Exception):
    """A command the current facts do not allow. Nothing was written."""

    def __init__(
        self,
        status: int,
        code: str,
        fields: tuple[str, ...] = (),
        retry: Retry = "never",
    ) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.fields = fields
        self.retry = retry


_ALLOWED = {
    State.DRAFT: frozenset({State.STARTED, State.CANCELLED, State.MISSED}),
    State.STARTED: frozenset({State.COMPLETED, State.SHORTENED}),
}


def require_transition(
    current: State, target: State, version: int, expected_version: int
) -> None:
    if current not in _ALLOWED:
        raise Refused(409, "session_ended", retry="after_refresh")
    if version != expected_version:
        raise Refused(409, "stale_version", retry="after_refresh")
    if target not in _ALLOWED[current]:
        raise Refused(409, "transition_not_allowed", retry="after_refresh")


def require_time(
    at: datetime,
    now: datetime,
    started_at: datetime | None,
    field: str = "occurred_at",
) -> None:
    """Compare instants. An end equal to the start is valid."""
    if at.timestamp() > (now + CLOCK_TOLERANCE).timestamp():
        raise Refused(422, "time_in_future", (field,))
    if started_at is not None and at.timestamp() < started_at.timestamp():
        raise Refused(422, "reversed_times", (field,))
