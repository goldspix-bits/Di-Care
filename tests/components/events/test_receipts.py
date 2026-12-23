from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID

import pytest

from app.events.service import Command

COMMAND = Command(
    command_key=UUID(int=701),
    event_id=UUID(int=702),
    correlation_id=UUID(int=703),
    device_id=UUID(int=704),
    sequence=1,
    event_type="observation.recorded",
    occurred_at=datetime(2026, 12, 20, 23, 45, tzinfo=UTC),
    payload={"quantity": 2, "kind": "synthetic"},
    destination="observations",
)


def test_hash_uses_canonical_keys_and_utc() -> None:
    same = replace(
        COMMAND,
        payload={"kind": "synthetic", "quantity": 2},
        occurred_at=COMMAND.occurred_at.astimezone(
            timezone(timedelta(hours=5, minutes=30))
        ),
    )
    assert same.encode() == COMMAND.encode()
    assert len(COMMAND.encode()[0]) == 32


def test_hash_covers_the_complete_command() -> None:
    changes = (
        replace(COMMAND, event_id=UUID(int=705)),
        replace(COMMAND, correlation_id=UUID(int=705)),
        replace(COMMAND, device_id=UUID(int=705)),
        replace(COMMAND, sequence=2),
        replace(COMMAND, event_type="observation.corrected"),
        replace(COMMAND, occurred_at=COMMAND.occurred_at + timedelta(seconds=1)),
        replace(COMMAND, payload={"quantity": 3}),
        replace(COMMAND, destination="another.queue"),
    )
    assert all(changed.encode()[0] != COMMAND.encode()[0] for changed in changes)


def test_invalid_provenance_and_json_are_rejected() -> None:
    with pytest.raises(ValueError):
        replace(COMMAND, sequence=0)
    with pytest.raises(ValueError):
        replace(COMMAND, occurred_at=COMMAND.occurred_at.replace(tzinfo=None))
    with pytest.raises(ValueError):
        replace(COMMAND, payload={"quantity": float("nan")}).encode()


def test_capture_without_a_device_has_neither_device_nor_sequence() -> None:
    browser = replace(COMMAND, device_id=None, sequence=None)
    assert browser.encode()[0] != COMMAND.encode()[0]
    with pytest.raises(ValueError):
        replace(COMMAND, device_id=None)
    with pytest.raises(ValueError):
        replace(COMMAND, sequence=None)
