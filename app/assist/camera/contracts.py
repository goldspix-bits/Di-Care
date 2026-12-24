"""Wire contract for the camera trial, version 1."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from app.sessions.contracts import CommandReceipt, Model, Quantity

CONTRACT_VERSION = "1.0.0"
CameraOutcome = Literal["read", "stale", "ambiguous", "unreadable", "unavailable"]


class CameraImage(Model):
    """`by_hand` is the nearest reading of a person within half an hour."""

    image_id: UUID
    taken_at: datetime
    outcome: CameraOutcome
    value: Quantity | None
    by_hand: Quantity | None
    by_hand_at: datetime | None
    same: bool | None


class CameraTrial(Model):
    """The last 24 hours of one camera. `gaps` starts each hour without a picture."""

    camera: str
    meter_id: UUID
    unit: str
    every_minutes: int
    images: tuple[CameraImage, ...]
    gaps: tuple[datetime, ...]
    compared: int
    exact: int


class CameraTrials(Model):
    trials: tuple[CameraTrial, ...]


class CameraResult(Model):
    receipt: CommandReceipt
    outcome: CameraOutcome
