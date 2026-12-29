from typing import Any

import pytest
from pydantic import ValidationError

from app.stock.issue.contracts import ReplacementRequest

SCAN: dict[str, Any] = {
    "occurred_at": "2026-03-30T12:00:00Z", "serial": "dz-2", "serial_version": 0,
    "capture": "barcode", "reason": "clotted",
}  # fmt: skip


def test_a_replacement_needs_a_reason_and_no_kit() -> None:
    found = ReplacementRequest.model_validate(SCAN)
    assert (found.serial, found.kit) == ("DZ-2", None)
    with pytest.raises(ValidationError):
        ReplacementRequest.model_validate({**SCAN, "reason": None})


def test_only_a_typed_code_is_explained() -> None:
    typed = {**SCAN, "capture": "manual"}
    for wrong in (typed, {**SCAN, "capture_reason": "torn_label"}):
        with pytest.raises(ValidationError, match="Only a manual capture"):
            ReplacementRequest.model_validate(wrong)
    ReplacementRequest.model_validate({**typed, "capture_reason": "torn_label"})


def test_a_replacement_can_name_the_dialyzer_that_it_follows() -> None:
    named = ReplacementRequest.model_validate({**SCAN, "replaces": "dz-1"})
    assert named.replaces == "DZ-1"
    # What was sent without it stays the same command.
    assert "replaces" not in ReplacementRequest.model_validate(SCAN).model_dump()
