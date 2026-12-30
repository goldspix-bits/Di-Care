import json
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused
from app.stock.counts.contracts import CountResult
from app.stock.counts.routes import count_router
from app.stock.counts.rules import CentreVariance
from app.stock.counts.service import Counted, _decode_cursor, _exposure, _plain

KEY = UUID(int=50)
BINDING = Binding(
    subject="synthetic",
    role="capture",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
POLICY = CentreVariance(
    value_threshold_minor=1,
    currency="INR",
    operator_id=UUID(int=1),
    site_id=UUID(int=3),
    entity_id=UUID(int=4),
)
BODY = {
    "counted_at": "2026-03-30T12:00:00Z",
    "lines": [
        {"item_id": str(UUID(int=1)), "lot_id": str(UUID(int=2)), "observed": "3"}
    ],
}
RESULT = CountResult.model_validate(
    {
        "receipt": {"event_id": KEY, "accepted_at": "2026-03-30T12:00:01Z"},
        "count": {
            "count_id": KEY,
            "counted_at": "2026-03-30T12:00:00Z",
            "business_date": "2026-03-30",
            "recorded_at": "2026-03-30T12:00:01Z",
            "source_version": "0" * 64,
            "value_threshold_minor": 1,
            "lines": [],
        },
    }
)


def client(calls: list[str], *policies: CentreVariance) -> TestClient:
    def person(request: Request) -> tuple[str, Binding]:
        calls.append(request.method)
        return "synthetic", BINDING

    app = FastAPI()
    app.add_exception_handler(Refused, refused)
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    app.include_router(count_router(access, person, person, policies))
    return TestClient(app)


def test_count_passes_the_site_policy_and_checks_the_login_twice() -> None:
    calls: list[str] = []
    for created, status in ((True, 201), (False, 200)):
        with patch(
            "app.stock.counts.routes.service.record_count",
            return_value=Counted(RESULT, created),
        ) as record:
            response = client(calls, POLICY).post(
                "/api/v1/counts", json=BODY, headers={"Idempotency-Key": str(KEY)}
            )
        assert response.status_code == status
        assert record.call_args.args[-1] == POLICY
        assert record.call_args.args[3] == KEY
    assert calls == ["POST"] * 4


def test_refusal_names_the_line() -> None:
    error = Refused(422, "unknown_lot", ("lines.0",))
    with patch("app.stock.counts.routes.service.record_count", side_effect=error):
        response = client([]).post(
            "/api/v1/counts", json=BODY, headers={"Idempotency-Key": str(KEY)}
        )
    assert response.status_code == 422
    assert (response.json()["code"], response.json()["fields"]) == (
        "unknown_lot",
        ["lines.0"],
    )


@pytest.mark.parametrize(
    "value", ["", "!", "bnVsbA==", "WzEsMl0=", "WyIyMDI2IiwgIngiXQ=="]
)
def test_forged_cursors_are_refused(value: str) -> None:
    with pytest.raises(Refused, match="invalid_cursor"):
        _decode_cursor(value)


def test_long_products_are_shown_without_rounding() -> None:
    delta = Decimal("-99999999999999.999999")
    exposure = _exposure(delta, 9223372036854775807)
    assert exposure == "922337203685477580690776627963145.224193"
    assert _plain(Decimal("100")) == "100" and _plain(Decimal("0.500000")) == "0.5"


def test_published_contract_describes_every_count_route() -> None:
    document: dict[str, Any] = json.loads(
        Path("contracts/openapi.json").read_text(encoding="utf-8")
    )
    assert document["x-contract-versions"]["counts"] == "1.0.0"
    published = {
        (method, path)
        for path, item in document["paths"].items()
        for method, operation in item.items()
        if "counts" in operation.get("tags", [])
    }
    assert published == {
        ("post", "/api/v1/counts"),
        ("get", "/api/v1/counts/{count_id}"),
        ("get", "/api/v1/variance-cases"),
    }


@pytest.mark.parametrize("field", ["operator_id", "site_id", "entity_id"])
def test_the_policy_of_another_centre_never_applies(field: str) -> None:
    other = POLICY.model_copy(update={field: UUID(int=99)})
    for policies, expected in (((other,), None), ((other, POLICY), POLICY)):
        with patch(
            "app.stock.counts.routes.service.record_count",
            return_value=Counted(RESULT, True),
        ) as record:
            client([], *policies).post(
                "/api/v1/counts", json=BODY, headers={"Idempotency-Key": str(KEY)}
            )
        assert record.call_args.args[-1] == expected
