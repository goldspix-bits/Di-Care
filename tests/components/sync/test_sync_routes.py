from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Event, Lock
from time import monotonic, sleep
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.contracts import CommandReceipt
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused
from app.sync.contracts import (
    DeviceList,
    DeviceResult,
    EventResult,
    Quarantine,
    SyncResult,
    WorkingCopy,
)
from app.sync.routes import sync_router
from app.sync.service import Changed

KEY, DEVICE, EVENT, METER = (UUID(int=i) for i in (50, 60, 70, 80))
NOW = datetime(2026, 3, 30, 12, tzinfo=UTC)
AT = "2026-03-30T12:00:00Z"
BINDING = Binding(
    subject="synthetic",
    role="capture",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)
READING = {
    "kind": "reading",
    "request": {
        "meter_id": str(METER),
        "value": "9",
        "unit": "ppm",
        "captured_at": AT,
    },
}
SENT: dict[str, Any] = {
    "sequence": 1,
    "event_id": str(EVENT),
    "recorded_by": str(KEY),
    "body": READING,
}
SERVICE = "app.sync.routes.service."
HERE = f"/api/v1/devices/{DEVICE}"
HEADERS = {"Idempotency-Key": str(KEY)}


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
    app.include_router(sync_router(access, reader, writer))
    return TestClient(app)


def test_a_batch_is_answered_event_by_event() -> None:
    calls: list[str] = []
    row = EventResult(
        sequence=1, event_id=EVENT, status="quarantined", reason="no_cover"
    )
    with patch(SERVICE + "sync", return_value=SyncResult(results=(row,))) as run:
        answer = client(calls).post(HERE + "/sync", json={"events": [SENT]})
    assert answer.status_code == 200
    assert answer.json()["results"][0]["reason"] == "no_cover"
    assert run.call_args.args[1:4] == ("synthetic", BINDING, DEVICE)
    assert calls == ["write"] * 2


@pytest.mark.parametrize(
    "events",
    [
        [],
        [SENT] * 2,
        [{**SENT, "sequence": 2}, SENT],
        [{**SENT, "sequence": n} for n in range(1, 52)],
        [{**SENT, "sequence": 0}],
        [{**SENT, "sequence": "1"}],
        [{**SENT, "recorded_by": None}],
        # A release needs the server. No device can bring one along.
        [{**SENT, "body": {**READING, "kind": "release"}}],
    ],
)
def test_a_malformed_batch_is_refused(events: list[dict[str, Any]]) -> None:
    with patch(SERVICE + "sync") as run:
        answer = client([]).post(HERE + "/sync", json={"events": events})
    assert answer.status_code == 422
    run.assert_not_called()


@pytest.mark.parametrize(
    ("route", "name", "body"),
    [
        ("enrol", "enrol_device", {"occurred_at": AT, "key_ref": "safe/one"}),
        ("revoke", "revoke_device", {"occurred_at": AT, "reason": "lost"}),
    ],
)
def test_devices_are_changed_with_a_key(
    route: str, name: str, body: dict[str, str]
) -> None:
    calls: list[str] = []
    receipt = CommandReceipt(event_id=KEY, accepted_at=NOW)
    for created, status in ((True, 201), (False, 200)):
        done = Changed(DeviceResult(receipt=receipt, device_id=DEVICE), created)
        with patch(SERVICE + name, return_value=done) as run:
            answer = client(calls).post(f"{HERE}/{route}", json=body, headers=HEADERS)
        assert (answer.status_code, answer.json()["device_id"]) == (status, str(DEVICE))
        assert run.call_args.args[1:5] == ("synthetic", BINDING, KEY, DEVICE)
    assert calls == ["write"] * 4
    with patch(SERVICE + name) as run:
        assert client([]).post(f"{HERE}/{route}", json=body).status_code >= 400
    run.assert_not_called()


def test_many_tablets_at_once_leave_room_for_everybody_else() -> None:
    """After an outage all of them send. The service has 40 threads for everything."""
    go, lock, running, most = Event(), Lock(), 0, 0

    def work(*_: Any) -> SyncResult:
        nonlocal running, most
        with lock:
            running += 1
            most = max(most, running)
        assert go.wait(20)
        with lock:
            running -= 1
            if running == 0:
                # One that fails gives its place back too.
                raise Refused(403, "device_not_proven")
        return SyncResult(results=())

    kept = Quarantine(events=(), total=0, waiting=0, oldest_received_at=None)
    with (
        patch(SERVICE + "sync", side_effect=work),
        patch(SERVICE + "read_quarantine", return_value=kept),
        client([]) as http,
        ThreadPoolExecutor(61) as pool,
    ):
        sent = [
            pool.submit(http.post, HERE + "/sync", json={"events": [SENT]})
            for _ in range(60)
        ]
        try:
            until = monotonic() + 20
            while most < 2 and monotonic() < until:
                sleep(0.01)
            assert most == 2
            other = pool.submit(http.get, "/api/v1/sync/quarantine")
            assert other.result(timeout=5).status_code == 200
        finally:
            go.set()
        answers = {one.result(timeout=20).status_code for one in sent}
    assert most == 2
    assert answers <= {200, 403} and 200 in answers


def test_the_quarantine_is_read_live() -> None:
    calls: list[str] = []
    kept = Quarantine(events=(), total=0, waiting=3, oldest_received_at=NOW)
    with patch(SERVICE + "read_quarantine", return_value=kept):
        answer = client(calls).get("/api/v1/sync/quarantine")
    assert (answer.status_code, answer.json()["waiting"]) == (200, 3)
    assert answer.headers["cache-control"] == "no-store"
    assert calls == ["read"] * 2


def test_the_care_team_sends_and_a_manager_administers() -> None:
    roles = FixedRoles()
    assert roles.permits("capture", "device.sync")
    for action in ("device.enrol", "device.revoke", "sync.read"):
        assert roles.permits("manager", action)
        assert not roles.permits("capture", action)
    for role in ("manager", "billing", "release"):
        assert not roles.permits(role, "device.sync")


def test_copies_and_devices_are_read_live() -> None:
    copy = WorkingCopy(
        taken_at=NOW, sessions=(), kits=(), serials=(), lots=(), complete=True
    )
    for path, name, found in (
        (HERE + "/copy", "read_copy", copy),
        ("/api/v1/devices", "list_devices", DeviceList(devices=(), more=False)),
    ):
        calls: list[str] = []
        with (
            patch(SERVICE + name, return_value=found) as run,
            patch("app.sync.routes.note_contact") as noted,
        ):
            answer = client(calls).get(path, headers={"x-device-proof": "secret"})
        assert answer.status_code == 200
        # Only a tablet that got its lists counts as seen.
        assert noted.call_count == (name == "read_copy")
        assert ("secret" in run.call_args.args) == (name == "read_copy")
        assert answer.headers["cache-control"] == "no-store"
        assert calls == ["read"] * 2
    with (
        patch(SERVICE + "read_copy", side_effect=Refused(409, "device_revoked")),
        patch("app.sync.routes.note_contact") as noted,
    ):
        assert client([]).get(HERE + "/copy").json()["code"] == "device_revoked"
    noted.assert_not_called()
