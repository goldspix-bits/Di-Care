from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.identity.access import _ROLES, PRIVILEGED
from app.stock.opening.contracts import OpeningCountRequest, OpeningSignature

AT = "2026-03-30T12:00:00Z"
LINE: dict[str, Any] = {
    "item_id": str(UUID(int=1)), "conversion_id": str(UUID(int=2)), "quantity": "2",
    "lot_code": "L-1", "expiry": "2099-01-01", "serials": ["A-1", "A-2"],
}  # fmt: skip


def test_a_label_is_counted_once_over_all_lines() -> None:
    other = {**LINE, "lot_code": "L-2", "serials": ["A-3"]}
    OpeningCountRequest.model_validate({"counted_at": AT, "lines": [LINE, other]})
    twice = {**other, "serials": ["A-2"]}
    with pytest.raises(ValidationError, match="Each label is used once"):
        OpeningCountRequest.model_validate({"counted_at": AT, "lines": [LINE, twice]})


def test_an_empty_count_and_an_unexplained_signature_are_refused() -> None:
    with pytest.raises(ValidationError):
        OpeningCountRequest.model_validate({"counted_at": AT, "lines": []})
    signed = {"signed_at": AT, "verdict": "sign", "proof_id": str(UUID(int=3))}
    with pytest.raises(ValidationError):
        OpeningSignature.model_validate(signed)
    OpeningSignature.model_validate({**signed, "reason": "counted_again"})


def test_only_the_manager_signs_and_needs_a_second_factor() -> None:
    signers = {role for role, held in _ROLES.items() if "stock.opening.sign" in held}
    assert signers == {"manager"}
    assert "stock.opening.sign" in PRIVILEGED
