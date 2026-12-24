"""Which files an operator is authorised to take, and from whom."""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

Word = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9/_.:-]{0,79}$")]


class SchemeIntake(BaseModel):
    """One state, one scheme and one billing entity, with its named officers."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    operator_id: UUID
    site_id: UUID
    entity_id: UUID
    source: Word
    scheme: Word
    state: Word
    # What the source calls the billing entity.
    entity_ref: Word
    officers: Annotated[tuple[UUID, ...], Field(min_length=1)]
