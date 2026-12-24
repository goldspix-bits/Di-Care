from typing import Any

import pytest
from pydantic import ValidationError

from app.identity.access import FixedRoles
from app.sessions.downtime.contracts import PaperRequest

SHEET: dict[str, Any] = {
    "paper_ref": " dt-7 ", "station_id": "00000000-0000-0000-0000-000000000001",
    "started_at": "2026-03-30T06:00:00Z", "ended_at": "2026-03-30T10:00:00Z",
    "outcome": "completed",
}  # fmt: skip


def test_a_sheet_holds_the_whole_treatment() -> None:
    assert PaperRequest.model_validate(SHEET).paper_ref == "DT-7"
    for wrong in (
        {"ended_at": "2026-03-30T06:00:00Z"},
        {"outcome": "shortened"},
        {"paper_ref": "a b"},
    ):
        with pytest.raises(ValidationError):
            PaperRequest.model_validate({**SHEET, **wrong})


def test_nobody_enters_and_compares() -> None:
    roles = FixedRoles()
    for role in ("capture", "technician", "manager"):
        enters = roles.permits(role, "session.start")
        assert enters != roles.permits(role, "downtime.review"), role
