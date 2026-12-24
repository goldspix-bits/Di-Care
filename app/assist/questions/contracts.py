"""Wire contract for approved questions, version 1."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from app.sessions.contracts import Model

CONTRACT_VERSION = "1.0.0"
Topic = Literal["stock_difference", "scan_coverage", "next_shift", "billing_review"]


class Question(Model):
    """`week_start` answers an earlier request to name a week."""

    text: Annotated[str, Field(min_length=3, max_length=300)]
    week_start: date | None = None


class AnswerLine(Model):
    text: str
    site_id: UUID | None = None


class Answer(Model):
    """Figures come from the usual lists, under the rights of whoever asks.

    `clarify` asks for a week. `declined` says why, and gives no figure.
    """

    outcome: Literal["answered", "clarify", "declined"]
    topic: Topic | None
    text: str
    lines: tuple[AnswerLine, ...] = ()
    week_start: date | None = None
    as_of: datetime | None = None
    # Where a person looks it up and acts on it.
    screen: Literal["Stock", "Weekly report", "Centre", "Billing"] | None = None
    weeks: tuple[date, ...] = ()
    model: str
