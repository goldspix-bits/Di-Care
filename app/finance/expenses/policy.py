"""What an operator agreed to for expenses."""

from pydantic import BaseModel, ConfigDict, Field


class ExpensePolicy(BaseModel):
    """What the operator agreed to. Without it, nobody can enter an expense."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    limit_minor: int = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
