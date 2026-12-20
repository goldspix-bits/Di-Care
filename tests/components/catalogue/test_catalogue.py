"""Catalogue input boundaries before PostgreSQL writes."""

from decimal import Decimal
from uuid import UUID

import pytest

from app.stock.catalogue.service import (
    Catalogue,
    CatalogueRejected,
    convert,
    exact_quantity,
    normalized_serial,
)


def test_exact_conversion() -> None:
    assert convert("2.500000", "3") == Decimal("7.500000")
    with pytest.raises(CatalogueRejected):
        convert("0.000001", "0.000001")
    for invalid in ("0", "-1", "NaN", "Infinity", "0.0000001"):
        with pytest.raises(CatalogueRejected):
            exact_quantity(invalid)


def test_normalized_serial() -> None:
    assert normalized_serial(" ab-1 ") == "AB-1"
    with pytest.raises(CatalogueRejected):
        normalized_serial("  ")


def test_label_preconditions() -> None:
    catalogue = Catalogue(engine=None)  # type: ignore[arg-type]
    scope = None  # Rejected proposals never reach the database boundary.
    with pytest.raises(CatalogueRejected):
        catalogue.issue_label(scope, UUID(int=1), "A", "OPERATOR", 1, "CHAIRSIDE")  # type: ignore[arg-type]
    with pytest.raises(CatalogueRejected):
        catalogue.issue_label(scope, UUID(int=1), "A", "BYO", 1, "WAREHOUSE")  # type: ignore[arg-type]
