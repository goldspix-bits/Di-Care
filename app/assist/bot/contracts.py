"""Wire contract for the photo bot, version 1."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from app.assist.photos.contracts import PhotoReading
from app.sessions.contracts import CommandReceipt, Model

CONTRACT_VERSION = "1.0.0"
Number = Annotated[str, Field(pattern=r"^\+[1-9][0-9]{7,14}$")]
Outcome = Literal[
    "admitted", "unknown_sender", "ended_sender", "over_limit", "group_message"
]


class PhoneRequest(Model):
    enrolled_at: AwareDatetime
    number: Number
    person_id: UUID


class PhoneEndRequest(Model):
    ended_at: AwareDatetime


class Phone(Model):
    """Only the last three digits are shown. The number itself is not kept."""

    phone_id: UUID
    last_digits: str
    person_id: UUID
    enrolled_at: datetime
    ended_at: datetime | None


class PhoneResult(Model):
    receipt: CommandReceipt
    phone: Phone


class BotCount(Model):
    outcome: Outcome
    messages: int


class BotBoard(Model):
    """The phones of this place, and what the bot did with messages for 7 days."""

    route: Literal["off", "stand_in"]
    phones: tuple[Phone, ...]
    counts: tuple[BotCount, ...]


class BotReply(Model):
    """What the bot writes back. It names no patient, no serial and no session."""

    outcome: Outcome
    text: str
    photo: PhotoReading | None
