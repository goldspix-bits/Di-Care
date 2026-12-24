from typing import Any

import pytest
from pydantic import ValidationError

from app.identity.access import FixedRoles
from app.roster.walkins.contracts import WalkInRequest

BODY: dict[str, Any] = {
    "recorded_at": "2026-03-30T12:00:00Z", "service_date": "2026-03-30",
    "shift_code": "AM", "patient_ref": " P-1 ", "booked_service": "HD",
    "payer_code": "PAYER", "reason": "transferred_today",
}  # fmt: skip


def test_a_walk_in_names_the_patient_and_the_reason() -> None:
    assert WalkInRequest.model_validate(BODY).patient_ref == "P-1"
    for field in ("patient_ref", "reason", "shift_code"):
        with pytest.raises(ValidationError):
            WalkInRequest.model_validate({**BODY, field: " "})


def test_only_a_manager_adds_a_walk_in() -> None:
    roles = FixedRoles()
    assert roles.permits("manager", "roster.walk_in")
    for role in ("capture", "technician", "stores", "billing", "admin"):
        assert not roles.permits(role, "roster.walk_in")
