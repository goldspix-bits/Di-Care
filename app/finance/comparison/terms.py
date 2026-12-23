"""The approved mapping from a delivered service to its price key."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.finance.contracts.pricing import Code, RateKey


class BillingTerm(BaseModel):
    """One row for each booked service, payer and actual ownership."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    booked_service: str
    payer: Code
    ownership: Literal["FIRST", "REPEAT", "BYO"]
    setting: Code
    contract: Code
    package: Code
    service: Code
    invoice_due_days: Annotated[int, Field(ge=0, le=365)]

    @property
    def rate_key(self) -> RateKey:
        return RateKey(
            setting=self.setting,
            payer=self.payer,
            contract=self.contract,
            package=self.package,
            service=self.service,
        )


def find_term(
    terms: tuple[BillingTerm, ...], booked: str, payer: str, ownership: str | None
) -> BillingTerm | None:
    for term in terms:
        if (term.booked_service, term.payer, term.ownership) == (
            booked,
            payer,
            ownership,
        ):
            return term
    return None
