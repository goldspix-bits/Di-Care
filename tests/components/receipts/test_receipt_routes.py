from datetime import UTC, date, datetime
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.finance.receipts.contracts import (
    EvidenceFile,
    EvidenceResult,
    ExpenseDetail,
    ExpenseDetails,
)
from app.finance.receipts.routes import receipt_router
from app.finance.receipts.service import MAX_BYTES, Kept, media_type
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.contracts import CommandReceipt
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused

KEY = UUID(int=50)
NOW = datetime(2026, 12, 1, 8, tzinfo=UTC)
SERVICE = "app.finance.receipts.service."
UPLOAD = "/api/v1/evidence?occurred_at=2026-12-01T08:00:00Z"
BINDING = Binding(
    subject="synthetic",
    role="billing",
    scope=Scope(*(UUID(int=i) for i in range(1, 6))),
)
KEPT = EvidenceResult(
    receipt=CommandReceipt(event_id=KEY, accepted_at=NOW),
    evidence=EvidenceFile(
        evidence_id=KEY, media_type="image/png", size=9, uploaded_by=KEY,
        uploaded_at=NOW, seen_before=None,
    ),
)  # fmt: skip


def client(calls: list[str]) -> TestClient:
    def reader(request: Request) -> tuple[str, Binding]:
        calls.append("read")
        return "synthetic", BINDING

    def writer(request: Request) -> tuple[str, Binding]:
        calls.append("write")
        return "synthetic", BINDING

    app = FastAPI()
    app.add_exception_handler(Refused, refused)
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    app.include_router(receipt_router(access, reader, writer))
    return TestClient(app)


def test_a_photo_is_kept_with_a_key() -> None:
    calls: list[str] = []
    headers = {"Idempotency-Key": str(KEY)}
    for created, status in ((True, 201), (False, 200)):
        with patch(SERVICE + "keep_file", return_value=Kept(KEPT, created)) as run:
            answer = client(calls).post(UPLOAD, content=b"bytes", headers=headers)
        assert answer.status_code == status
        assert run.call_args.args[-1] == b"bytes"
    assert calls == ["write"] * 4
    with patch(SERVICE + "keep_file") as run:
        large = client([]).post(UPLOAD, content=b"1" * (MAX_BYTES + 1), headers=headers)
        no_key = client([]).post(UPLOAD, content=b"bytes")
    assert (large.status_code, no_key.status_code) == (413, 422)
    run.assert_not_called()


def test_a_photo_is_shown_and_can_run_nothing() -> None:
    calls: list[str] = []
    with patch(SERVICE + "read_file", return_value=("image/png", b"bytes")):
        answer = client(calls).get(f"/api/v1/evidence/{KEY}")
    assert (answer.content, answer.headers["content-type"]) == (b"bytes", "image/png")
    assert "sandbox" in answer.headers["content-security-policy"]
    assert answer.headers["x-content-type-options"] == "nosniff"
    assert answer.headers["cache-control"] == "no-store"
    assert calls == ["read"] * 2


def test_details_are_read_live() -> None:
    found = ExpenseDetails(
        details=(
            ExpenseDetail(
                expense_id=KEY, supplier="Synthetic", billed_on=date(2026, 12, 1),
                asset_ref=None, evidence_id=None, evidence_type=None, similar=(KEY,),
            ),
        )
    )  # fmt: skip
    with patch(SERVICE + "read_details", return_value=found):
        answer = client([]).get("/api/v1/expense-details")
    assert answer.json()["details"][0]["similar"] == [str(KEY)]
    assert answer.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    ("content", "found"),
    [
        (b"\xff\xd8\xff\xe1", "image/jpeg"),
        (b"\x89PNG\r\n\x1a\n", "image/png"),
        (b"RIFF\0\0\0\0WEBPVP8 ", "image/webp"),
        (b"%PDF-1.7", "application/pdf"),
        (b"<svg onload=x>", None),
        (b"", None),
    ],
)
def test_a_file_is_known_by_its_content(content: bytes, found: str | None) -> None:
    assert media_type(content) == found
