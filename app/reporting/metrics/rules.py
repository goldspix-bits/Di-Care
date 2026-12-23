"""Weekly scan metrics, without any storage.

An eligible session was delivered, whether completed or shortened. It is
verified only when every serial used in it was read by barcode. Change
DEFINITION_VERSION whenever a result for the same facts could change.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal, get_args

DEFINITION_VERSION = 1

Metric = Literal["verified_coverage", "unverified_capture", "no_recorded_use"]
Unknown = Literal["no_roster", "no_eligible_sessions"]
METRICS: tuple[Metric, ...] = get_args(Metric)
DELIVERED = frozenset({"completed", "shortened"})


@dataclass(frozen=True)
class Session:
    """An eligible session and how each serial used in it was captured."""

    id: str
    captures: tuple[str, ...]


@dataclass(frozen=True)
class Value:
    metric: Metric
    numerator: int | None
    denominator: int | None
    unknown_reason: Unknown | None


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def classify(captures: Sequence[str]) -> Metric:
    """Every eligible session falls under exactly one metric."""
    if not captures:
        return "no_recorded_use"
    if all(capture == "barcode" for capture in captures):
        return "verified_coverage"
    return "unverified_capture"


def counted(metric: str, captures: Sequence[str]) -> bool:
    return classify(captures) == metric


def is_unresolved(state: str, booked: date, today: date) -> bool:
    """A running session, or a past booking whose outcome nobody recorded."""
    return state == "started" or (state == "draft" and booked < today)


def distinct(sessions: Iterable[Session]) -> list[Session]:
    found: dict[str, Session] = {}
    for session in sessions:
        if found.setdefault(session.id, session) != session:
            raise ValueError("Two versions of one session conflict")
    return list(found.values())


def summarise(sessions: Iterable[Session], *, roster: bool) -> tuple[Value, ...]:
    """Without a roster nothing is known, which differs from no deliveries."""
    eligible = distinct(sessions)
    if not eligible and not roster:
        return tuple(Value(metric, None, None, "no_roster") for metric in METRICS)
    return tuple(
        Value(
            metric,
            sum(counted(metric, session.captures) for session in eligible),
            len(eligible),
            None if eligible else "no_eligible_sessions",
        )
        for metric in METRICS
    )
