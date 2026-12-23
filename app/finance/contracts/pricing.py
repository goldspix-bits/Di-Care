"""Exact, read-only service pricing under a verified billing assignment."""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Annotated, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import Connection, text

from app.identity.access import Access, Binding
from app.identity.scope import Scope, scoped_transaction

Code = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")]


class ServiceDisposition(StrEnum):
    FIRST = "FIRST"
    REPEAT = "REPEAT"
    BYO = "BYO"


class RateKey(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    setting: Code
    payer: Code
    contract: Code
    package: Code
    service: Code


class Price(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    amount_minor: Annotated[int, Field(ge=0, lt=2**63)]
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    rate_revision: UUID
    mapping_revision: UUID
    package_version: Annotated[int, Field(gt=0, lt=2**31)]
    disposition: ServiceDisposition


class RateUnavailable(LookupError):
    """The exact service price is unavailable and requires review."""


class PriceLookup(Protocol):
    def lookup(
        self, subject: str, binding: Binding, key: RateKey, service_date: date
    ) -> Price: ...


_LOOKUP = text("""
    SELECT amount_minor, currency, rate_revision, mapping_revision, package_version, disposition
    FROM public.service_rate
    WHERE operator_id = :operator AND site_id = :site AND entity_id = :entity
      AND setting_code = :setting AND payer_code = :payer AND contract_code = :contract
      AND package_code = :package AND service_code = :service
      AND effective_dates @> CAST(:service_date AS date)
""")


def find_price(
    conn: Connection, scope: Scope, key: RateKey, service_date: date
) -> Price:
    """Look up on the caller's scoped transaction. The caller authorizes."""
    if scope.entity_id is None:
        raise RateUnavailable
    rows = conn.execute(
        _LOOKUP,
        dict(
            **key.model_dump(),
            operator=scope.operator_id,
            site=scope.site_id,
            entity=scope.entity_id,
            service_date=service_date,
        ),
    ).fetchmany(2)
    if not conn.scalar(text("SELECT public.scope_active()")):
        raise PermissionError
    if len(rows) != 1:
        raise RateUnavailable
    row = rows[0]
    return Price(
        amount_minor=row.amount_minor,
        currency=row.currency,
        rate_revision=row.rate_revision,
        mapping_revision=row.mapping_revision,
        package_version=row.package_version,
        disposition=ServiceDisposition(row.disposition),
    )


@dataclass(frozen=True)
class PostgresPrices:
    access: Access

    def lookup(
        self, subject: str, binding: Binding, key: RateKey, service_date: date
    ) -> Price:
        if type(service_date) is not date:
            raise ValueError("A service date is required")
        self.access.read(subject, binding, "finance.rate.read")
        scope = binding.scope
        if scope.entity_id is None:
            raise RateUnavailable
        with scoped_transaction(self.access.engine, scope) as conn:
            return find_price(conn, scope, key, service_date)
