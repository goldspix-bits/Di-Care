import json

import pytest
from pydantic import ValidationError

from app.finance.contracts.fixture import Domain, fixture_rates, writer_for
from app.finance.contracts.pricing import RateKey, ServiceDisposition


def test_entire_service_key_is_required() -> None:
    key = dict(
        setting="outpatient",
        payer="demo",
        contract="standard",
        package="base",
        service="hd",
    )
    assert RateKey.model_validate(key).service == "hd"
    for name in key:
        with pytest.raises(ValidationError):
            RateKey.model_validate({k: v for k, v in key.items() if k != name})
        with pytest.raises(ValidationError):
            RateKey.model_validate({**key, name: " "})


def test_fixture_preserves_integer_amount_and_versions() -> None:
    source = {
        "operator_id": "00000000-0000-0000-0000-000000000001",
        "site_id": "00000000-0000-0000-0000-000000000002",
        "entity_id": "00000000-0000-0000-0000-000000000003",
        "key": dict(
            setting="outpatient",
            payer="demo",
            contract="standard",
            package="base",
            service="hd",
        ),
        "effective_from": "2026-01-01",
        "effective_until": None,
        "price": {
            "amount_minor": 9_007_199_254_740_993,
            "currency": "INR",
            "rate_revision": "00000000-0000-0000-0000-000000000004",
            "mapping_revision": "00000000-0000-0000-0000-000000000005",
            "package_version": 4,
            "disposition": "BYO",
        },
    }
    (selected,) = fixture_rates(json.dumps([source]))
    assert selected.price.amount_minor == 9_007_199_254_740_993
    assert selected.price.rate_revision.int == 4
    assert selected.price.mapping_revision.int == 5
    assert selected.price.package_version == 4
    assert selected.price.disposition is ServiceDisposition.BYO
    source["price"] = {**selected.price.model_dump(mode="json"), "amount_minor": 1.5}
    with pytest.raises(ValidationError):
        fixture_rates(json.dumps([source]))


def test_writer_registry_has_one_local_owner_per_domain() -> None:
    assert writer_for(Domain.SERVICE_RATES).value == "synthetic_fixture"
    assert writer_for(Domain.SERVICE_MAPPING).value == "synthetic_fixture"
    assert writer_for(Domain.INVOICE_OBSERVATIONS).value == "synthetic_fixture"
    assert writer_for(Domain.BILLING_REVIEW).value == "care_review"
