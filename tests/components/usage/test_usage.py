import json
import tomllib
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.release import RELEASE
from app.sessions.lifecycle import Refused
from app.sessions.routes import refused
from app.usage.contracts import UsageReport
from app.usage.policy import DESTINATION, UsagePolicy, load
from app.usage.routes import usage_router
from app.usage.service import last_week

BINDING = Binding(
    subject="synthetic",
    role="admin",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)


def test_every_place_names_the_same_release() -> None:
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    web = json.loads(Path("web/package.json").read_text(encoding="utf-8"))
    assert project["project"]["version"] == web["version"] == RELEASE


def test_a_wrong_setting_never_counts_as_consent() -> None:
    assert load({}) == UsagePolicy()
    assert load({}).wanted is None
    assert load({"DI_CARE_USAGE_REPORTING": "off"}).wanted is False
    for name, value in (
        ("DI_CARE_USAGE_REPORTING", "false"),
        ("DI_CARE_USAGE_URL", "http://reports.example.invalid"),
        ("DI_CARE_USAGE_URL", "https://name@reports.example.invalid"),
        ("DI_CARE_USAGE_URL", "https://reports.example.invalid/?from=us"),
        ("DI_CARE_DEPLOYMENT_TYPE", "hospital"),
    ):
        with pytest.raises(ValidationError):
            load({name: value})


def test_this_release_has_no_address_yet() -> None:
    """Whoever sets one must also describe it in the README of this folder."""
    assert DESTINATION is None


def test_a_report_has_no_room_for_anything_else() -> None:
    assert set(UsageReport.model_fields) == {
        "schema_version", "deployment_id", "deployment_type", "release", "event",
        "week_start", "scan_used",
    }  # fmt: skip
    assert last_week(date(2026, 12, 24)) == date(2026, 12, 14)
    assert last_week(date(2026, 12, 21)) == date(2026, 12, 14)


def test_the_configuration_beats_the_screen_only_for_off() -> None:
    def caller(request: Request) -> tuple[str, Binding]:
        return "synthetic", BINDING

    app = FastAPI()
    app.add_exception_handler(Refused, refused)
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    app.include_router(
        usage_router(access, caller, caller, UsagePolicy(reporting="off"))
    )
    with patch.object(Access, "read"):
        answer = TestClient(app).post(
            "/api/v1/usage-reporting",
            headers={"Idempotency-Key": str(UUID(int=7))},
            json={
                "chosen_at": datetime(2026, 12, 24, tzinfo=UTC).isoformat(),
                "reporting": True,
                "seen": 0,
            },
        )
    assert answer.status_code == 409
    assert "off_by_configuration" in answer.text
