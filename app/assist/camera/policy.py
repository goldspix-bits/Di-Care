"""The cameras of the trial, as the operator approved them."""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class Camera(BaseModel):
    """One camera that sees one display, and no person or patient area.

    The camera itself crops the picture before it sends it.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")]
    operator_id: UUID
    site_id: UUID
    entity_id: UUID | None = None
    meter_id: UUID
    every_minutes: Annotated[int, Field(ge=5, le=1440)] = 60
    # An older picture says nothing about now.
    fresh_minutes: Annotated[int, Field(ge=1, le=1440)] = 15
    # Below this, a person would have to look.
    sure: Annotated[float, Field(ge=0.5, le=1)] = 0.9
