from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, ValidationError

from app.main import app
from tools.contracts.fixtures import error, event
from tools.contracts.generate import compatible, document, load_schema, outputs
from tools.contracts.migrations import next_revision


@pytest.mark.parametrize(("name", "sample"), [("errors", error()), ("events", event())])
def test_wire_examples(name: str, sample: dict[str, Any]) -> None:
    schema = load_schema(name)
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(
        schema, format_checker=Draft202012Validator.FORMAT_CHECKER
    )
    validator.validate(sample)
    with pytest.raises(ValidationError):
        validator.validate({**sample, "unexpected": "value"})
    with pytest.raises(ValidationError):
        validator.validate({**sample, "correlation_id": "invalid"})


def test_schema_changes() -> None:
    baseline = load_schema("events")
    current = deepcopy(baseline)
    current["properties"]["description"] = {"type": "string"}
    compatible(baseline, current)
    del current["properties"]["actor_id"]
    with pytest.raises(ValueError, match="actor_id"):
        compatible(baseline, current)


def test_annotations_may_change_but_routes_may_not() -> None:
    baseline = {"paths": {"/a": {}}, "x-planned-operations": [{"path": "/b"}]}
    compatible(baseline, {"paths": {"/a": {}, "/b": {}}})
    with pytest.raises(ValueError, match="/a"):
        compatible(baseline, {**baseline, "paths": {}})


def test_generated_artifacts_and_route_availability() -> None:
    first = outputs()
    assert outputs() == first
    assert all(path.read_text() == data for path, data in first.items())
    client = TestClient(app)
    assert client.get("/health").json() == {"status": "ok"}
    for operation in document()["x-planned-operations"]:
        assert (
            client.request(
                operation["method"], operation["path"].replace("{id}", "sample")
            ).status_code
            == 404
        )


def test_migration_sequence() -> None:
    assert int(next_revision(Config(str(Path("alembic.ini"))))) >= 3


@pytest.mark.parametrize("field", ["occurred_at", "received_at"])
@pytest.mark.parametrize(
    "value", ["broken", "2026-02-30T00:00:00Z", "2026-01-01T00:00:00+01:00"]
)
def test_event_time_requires_calendar_valid_utc(field: str, value: str) -> None:
    validator = Draft202012Validator(
        load_schema("events"), format_checker=Draft202012Validator.FORMAT_CHECKER
    )
    with pytest.raises(ValidationError):
        validator.validate({**event(), field: value})
    validator.validate({**event(), field: "2024-02-29T12:34:56.123Z"})
