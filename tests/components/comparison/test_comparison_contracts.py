import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.finance.comparison.contracts import InvoiceImport
from app.finance.comparison.service import _decode_cursor
from app.finance.comparison.terms import BillingTerm, find_term
from app.identity.access import FixedRoles
from app.identity.oidc import Settings
from app.sessions.lifecycle import Refused

TERM = {
    "booked_service": "HD",
    "payer": "SELF",
    "ownership": "FIRST",
    "setting": "centre",
    "contract": "C1",
    "package": "HD",
    "service": "HD-FIRST",
    "invoice_due_days": 7,
}


def body(**line: Any) -> dict[str, Any]:
    return {
        "occurred_at": "2026-01-05T06:00:00Z",
        "lines": [
            {
                "source": "ledger",
                "line_ref": "INV/2026-1",
                "revision": 1,
                "source_booking_id": "BK-1",
                "service_date": "2026-01-05",
                "code": "HD-FIRST",
                "amount_minor": 0,
                "currency": "INR",
                "ownership": None,
                **line,
            }
        ],
    }


def test_a_zero_amount_and_an_unstated_ownership_are_kept_as_given() -> None:
    (line,) = InvoiceImport.model_validate(body()).lines
    assert (line.amount_minor, line.ownership) == (0, None)


@pytest.mark.parametrize(
    "change",
    [
        {"amount_minor": -1},
        {"amount_minor": 1.5},
        {"amount_minor": "100"},
        {"currency": "rupees"},
        {"revision": 0},
        {"line_ref": ""},
        {"ownership": "FREE"},
        {"service_date": "05/01/2026"},
        {"patient_ref": "P1"},
    ],
)
def test_ambiguous_invoice_lines_are_rejected(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        InvoiceImport.model_validate(body(**change))


def test_every_nullable_fact_must_be_stated_and_a_revision_sent_once() -> None:
    silent = body()
    del silent["lines"][0]["amount_minor"]
    with pytest.raises(ValidationError):
        InvoiceImport.model_validate(silent)
    twice = body()
    twice["lines"] *= 2
    with pytest.raises(ValidationError):
        InvoiceImport.model_validate(twice)


def test_terms_match_exactly_and_must_be_unique() -> None:
    term = BillingTerm.model_validate(TERM)
    assert find_term((term,), "HD", "SELF", "FIRST") is term
    for wrong in (
        ("HD", "SELF", "BYO"),
        ("HD", "OTHER", "FIRST"),
        ("HD", "SELF", None),
    ):
        assert find_term((term,), *wrong) is None
    settings: dict[str, Any] = {
        "issuer": "https://id.example",
        "client_id": "client",
        "origin": "https://app.example",
        "bindings": [],
    }
    assert Settings.model_validate_json(json.dumps({**settings, "billing": [TERM]}))
    with pytest.raises(ValidationError, match="unique"):
        Settings.model_validate_json(json.dumps({**settings, "billing": [TERM, TERM]}))


def test_billing_and_chairside_roles_share_no_care_or_money_action() -> None:
    roles = FixedRoles()
    for action in ("finance.review.read", "finance.invoice.import", "finance.compare"):
        assert roles.permits("billing", action) and not roles.permits("capture", action)
    for action in ("session.start", "session.read", "stock.count", "roster.read"):
        assert roles.permits("capture", action) and not roles.permits("billing", action)
    assert not roles.permits("unknown", "site.read")


@pytest.mark.parametrize(
    "value", ["", "!", "bnVsbA==", "WzEsMl0=", "WyIyMDI2IiwgIngiXQ=="]
)
def test_forged_cursors_are_refused(value: str) -> None:
    with pytest.raises(Refused, match="invalid_cursor"):
        _decode_cursor(value)


def test_published_contract_describes_every_billing_route() -> None:
    document = json.loads(Path("contracts/openapi.json").read_text(encoding="utf-8"))
    assert document["x-contract-versions"]["billing"] == "1.0.0"
    published = {
        (method, path)
        for path, item in document["paths"].items()
        for method, operation in item.items()
        if "billing" in operation.get("tags", [])
    }
    assert published == {
        ("post", "/api/v1/billing/invoices"),
        ("post", "/api/v1/billing/comparisons"),
        ("get", "/api/v1/billing/reviews"),
        ("get", "/api/v1/billing/reviews/{session_id}"),
    }
