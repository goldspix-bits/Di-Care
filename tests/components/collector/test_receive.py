from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.collector.receive import create_app

GOOD = {
    "schema_version": 1,
    "deployment_id": str(uuid4()),
    "deployment_type": "managed",
    "release": "0.2.0",
    "event": "install",
}


@pytest.mark.parametrize(
    ("body", "status"),
    [
        (GOOD, 204),
        ({**GOOD, "hostname": "a.example"}, 422),
        ({**GOOD, "event": "patient"}, 422),
        ({**GOOD, "release": "1" * 2000}, 413),
        ([], 422),
    ],
)
def test_only_a_report_gets_in(body: Any, status: int) -> None:
    engine = MagicMock()
    answer = TestClient(create_app(engine)).post("/v1/reports", json=body)
    assert answer.status_code == status and answer.content == b""
    assert engine.begin.called == (status == 204)


def test_nothing_can_be_read_and_an_outage_asks_for_another_try() -> None:
    engine = MagicMock()
    engine.begin.side_effect = OperationalError("", {}, Exception())
    client = TestClient(create_app(engine))
    assert client.get("/v1/reports").status_code == 405
    assert client.get("/docs").status_code == 404
    assert client.post("/v1/reports", json=GOOD).status_code == 503
