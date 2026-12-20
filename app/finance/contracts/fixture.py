"""Synthetic billing fixture adapter and source ownership."""

from datetime import date
from enum import StrEnum
from types import MappingProxyType
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, TypeAdapter, model_validator
from sqlalchemy import Connection, text

from app.finance.contracts.pricing import Price, RateKey


class Domain(StrEnum):
    SERVICE_RATES = "service_rates"
    SERVICE_MAPPING = "service_mapping"
    INVOICE_OBSERVATIONS = "invoice_observations"
    BILLING_REVIEW = "billing_review"


class Writer(StrEnum):
    SYNTHETIC_FIXTURE = "synthetic_fixture"
    CARE_REVIEW = "care_review"


_WRITERS = MappingProxyType(
    {
        Domain.SERVICE_RATES: Writer.SYNTHETIC_FIXTURE,
        Domain.SERVICE_MAPPING: Writer.SYNTHETIC_FIXTURE,
        Domain.INVOICE_OBSERVATIONS: Writer.SYNTHETIC_FIXTURE,
        Domain.BILLING_REVIEW: Writer.CARE_REVIEW,
    }
)


def writer_for(domain: Domain) -> Writer:
    return _WRITERS[domain]


class FixtureRate(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    operator_id: UUID
    site_id: UUID
    entity_id: UUID
    key: RateKey
    effective_from: date
    effective_until: date | None
    price: Price

    @model_validator(mode="after")
    def validate_interval(self) -> Self:
        if (
            self.effective_until is not None
            and self.effective_until <= self.effective_from
        ):
            raise ValueError("The exclusive end must follow the effective start")
        return self


_FIXTURE: TypeAdapter[tuple[FixtureRate, ...]] = TypeAdapter(tuple[FixtureRate, ...])


def fixture_rates(contents: str | bytes) -> tuple[FixtureRate, ...]:
    rates = _FIXTURE.validate_json(contents)
    if not rates:
        raise ValueError("Fixture must contain at least one rate")
    return rates


_INSERT_RATE = text("""
    INSERT INTO public.service_rate
        (operator_id, site_id, entity_id, setting_code, payer_code, contract_code,
         package_code, service_code, effective_from, effective_until, amount_minor, currency,
         rate_revision, mapping_revision, package_version, disposition)
    VALUES (:operator_id, :site_id, :entity_id, :setting, :payer, :contract, :package,
            :service, :effective_from, :effective_until, :amount_minor, :currency,
            :rate_revision, :mapping_revision, :package_version, :disposition)
""")


def import_fixture_rates(conn: Connection, contents: str | bytes) -> None:
    """Load a fixture on an explicitly provisioned seed connection."""
    rows = [
        {
            **rate.model_dump(exclude={"key", "price"}),
            **rate.key.model_dump(),
            **rate.price.model_dump(),
            "disposition": rate.price.disposition.value,
        }
        for rate in fixture_rates(contents)
    ]
    with conn.begin_nested():
        conn.execute(_INSERT_RATE, rows)
