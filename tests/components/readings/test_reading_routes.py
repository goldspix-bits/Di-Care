from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.centre.outages.contracts import FaultList, FaultResult
from app.centre.outages.routes import outage_router
from app.centre.outages.service import Changed
from app.centre.readings.contracts import LoopView, ReadingResult, ReleaseResult
from app.centre.readings.routes import reading_router
from app.centre.readings.service import Read, Released
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.contracts import CommandReceipt, StationView
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused

KEY, LOOP, ASSET, METER = (UUID(int=i) for i in (50, 60, 70, 80))
NOW = datetime(2026, 3, 30, 12, tzinfo=UTC)
AT = "2026-03-30T12:00:00Z"
BINDING = Binding(
    subject="synthetic",
    role="capture",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
RECEIPT = CommandReceipt(event_id=KEY, accepted_at=NOW)
READING = {"meter_id": str(METER), "value": "12", "unit": "ppm", "captured_at": AT}
RELEASE = {
    "released_at": AT,
    "policy_revision": 1,
    "readings": [str(KEY)],
    "proof_id": str(KEY),
    "reason": "lab_check",
}
FAULT = {
    "observed_at": AT,
    "station_id": None,
    "reason": "pump_alarm",
    "owner_id": str(KEY),
    "due_at": "2026-03-30T16:00:00Z",
}
POSTS: dict[str, tuple[str, dict[str, Any], str, Any]] = {
    "reading": (
        "readings",
        READING,
        "app.centre.readings.routes.service.record_reading",
        Read(
            ReadingResult(receipt=RECEIPT, reading_id=KEY, review=None, held=False),
            True,
        ),
    ),
    "release": (
        f"loops/{LOOP}/release",
        RELEASE,
        "app.centre.readings.routes.service.release_loop",
        Released(
            ReleaseResult(
                receipt=RECEIPT, loop_id=LOOP, loop_version=4, valid_until=NOW
            ),
            True,
        ),
    ),
    "fault": (
        f"assets/{ASSET}/outages",
        FAULT,
        "app.centre.outages.routes.service.open_fault",
        Changed(FaultResult(receipt=RECEIPT, fault_id=KEY), True),
    ),
    "return": (
        f"outages/{KEY}/return",
        {"returned_at": AT},
        "app.centre.outages.routes.service.return_asset",
        Changed(FaultResult(receipt=RECEIPT, fault_id=KEY), True),
    ),
}
HEADERS = {"Idempotency-Key": str(KEY), "If-Match": '"3"'}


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
    app.include_router(reading_router(access, reader, writer))
    app.include_router(outage_router(access, reader, writer))
    return TestClient(app)


@pytest.mark.parametrize("name", POSTS)
def test_commands_use_the_key_and_check_the_login_twice(name: str) -> None:
    path, body, target, done = POSTS[name]
    calls: list[str] = []
    for created, status in ((True, 201), (False, 200)):
        with patch(target, return_value=type(done)(done.result, created)) as run:
            answer = client(calls).post(f"/api/v1/{path}", json=body, headers=HEADERS)
        assert answer.status_code == status, answer.text
        assert answer.json()["receipt"]["event_id"] == str(KEY)
        assert run.call_args.args[1:4] == ("synthetic", BINDING, KEY)
    assert calls == ["write"] * 4


def test_a_release_passes_the_loop_and_the_version_that_was_read() -> None:
    path, body, target, done = POSTS["release"]
    with patch(target, return_value=done) as run:
        client([]).post(f"/api/v1/{path}", json=body, headers=HEADERS)
    assert run.call_args.args[4:6] == (LOOP, 3)
    with patch(target, return_value=done) as run:
        answer = client([]).post(
            f"/api/v1/{path}", json=body, headers={"Idempotency-Key": str(KEY)}
        )
    assert answer.status_code >= 400
    run.assert_not_called()


@pytest.mark.parametrize("name", POSTS)
def test_commands_need_a_key(name: str) -> None:
    path, body, target, _ = POSTS[name]
    with patch(target) as run:
        answer = client([]).post(
            f"/api/v1/{path}", json=body, headers={"If-Match": '"3"'}
        )
    assert answer.status_code >= 400
    run.assert_not_called()


def test_the_loop_page_is_never_cached() -> None:
    view = LoopView(
        loop_id=LOOP,
        loop_version=3,
        readiness="held",
        policy_revision=None,
        checked_at=NOW,
        holds=(),
        checks=(),
    )
    calls: list[str] = []
    with patch("app.centre.readings.routes.service.read_loop", return_value=view):
        answer = client(calls).get(f"/api/v1/loops/{LOOP}")
    assert (answer.status_code, answer.json()["readiness"]) == (200, "held")
    assert answer.headers["cache-control"] == "no-store"
    assert calls == ["read"] * 2


def test_open_faults_are_listed() -> None:
    with patch(
        "app.centre.outages.routes.service.read_faults",
        return_value=FaultList(faults=()),
    ):
        answer = client([]).get("/api/v1/outages")
    assert (answer.status_code, answer.json()) == (200, {"faults": []})


@pytest.mark.parametrize(
    ("name", "change"),
    [
        ("reading", {"value": "-1"}),
        ("reading", {"value": 12}),
        ("reading", {"captured_at": "2026-03-30T12:00:00"}),
        ("reading", {"unit": ""}),
        ("reading", {"review": None}),
        ("release", {"readings": []}),
        ("release", {"policy_revision": 0}),
        ("release", {"policy_revision": "1"}),
        ("release", {"proof_id": None}),
        ("release", {"reason": "Looks fine"}),
        ("fault", {"owner_id": None}),
        ("fault", {"due_at": None}),
        ("fault", {"due_at": "2026-03-30T16:00:00"}),
        ("return", {"returned_at": None}),
    ],
)
def test_invalid_commands_are_refused(name: str, change: dict[str, Any]) -> None:
    path, body, target, _ = POSTS[name]
    with patch(target) as run:
        answer = client([]).post(
            f"/api/v1/{path}", json={**body, **change}, headers=HEADERS
        )
    assert answer.status_code == 422
    run.assert_not_called()


def test_the_person_who_releases_records_no_evidence() -> None:
    roles = FixedRoles()
    assert roles.permits("release", "loop.release")
    for action in ("reading.record", "loop.hold", "loop.contact", "session.start"):
        assert not roles.permits("release", action)
    assert roles.permits("capture", "reading.record")
    for role in ("capture", "billing", "manager"):
        assert not roles.permits(role, "loop.release")


def test_an_older_client_still_understands_a_station() -> None:
    schema = StationView.model_json_schema(mode="serialization")
    assert "out_of_service" in schema["properties"]
    assert "out_of_service" not in schema["required"]
