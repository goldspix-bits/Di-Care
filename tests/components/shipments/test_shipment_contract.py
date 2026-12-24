from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.stock.shipments.contracts import SettlementRequest, ShipmentRequest

SEND: dict[str, Any] = {
    "sent_at": "2026-03-30T12:00:00Z", "lot_id": str(UUID(int=1)),
    "to_site_id": str(UUID(int=2)), "to_entity_id": None,
}  # fmt: skip


def test_goods_are_a_quantity_or_labels() -> None:
    ShipmentRequest.model_validate({**SEND, "quantity": "2"})
    ShipmentRequest.model_validate({**SEND, "serials": ["dz-1", "dz-2"]})
    for wrong in ({}, {"quantity": "1", "serials": ["dz-1"]}):
        with pytest.raises(ValidationError, match="not both"):
            ShipmentRequest.model_validate({**SEND, **wrong})
    with pytest.raises(ValidationError, match="named once"):
        ShipmentRequest.model_validate({**SEND, "serials": ["dz-1", "DZ-1"]})


def test_a_settlement_says_why() -> None:
    body = {"settled_at": "2026-03-30T12:00:00Z", "outcome": "lost", "quantity": "1"}
    with pytest.raises(ValidationError):
        SettlementRequest.model_validate(body)
    SettlementRequest.model_validate({**body, "reason": "courier_lost_it"})
