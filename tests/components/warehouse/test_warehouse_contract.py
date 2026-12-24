from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.stock.warehouse.contracts import SupplierReturnRequest

BODY: dict[str, Any] = {
    "returned_at": "2026-03-30T12:00:00Z", "supplier": "Maker", "external_ref": "RMA-1",
    "lot_id": str(UUID(int=1)), "reason": "recalled",
}  # fmt: skip


def test_a_return_names_a_quantity_or_its_labels() -> None:
    SupplierReturnRequest.model_validate({**BODY, "quantity": "2"})
    found = SupplierReturnRequest.model_validate({**BODY, "serials": ["dz-1"]})
    assert found.serials == ("DZ-1",)
    for wrong in ({}, {"quantity": "1", "serials": ["dz-1"]}):
        with pytest.raises(ValidationError, match="not both"):
            SupplierReturnRequest.model_validate({**BODY, **wrong})
    with pytest.raises(ValidationError, match="named once"):
        SupplierReturnRequest.model_validate({**BODY, "serials": ["dz-1", "DZ-1"]})
