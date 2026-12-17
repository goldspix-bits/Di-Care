from typing import Any


def event() -> dict[str, Any]:
    return {
        "event_id": "00000000-0000-4000-a000-000000000001",
        "correlation_id": "00000000-0000-4000-a000-000000000002",
        "scope": {"operator_id": "00000000-0000-4000-a000-000000000003"},
        "actor_id": "00000000-0000-4000-a000-000000000004",
        "occurred_at": "2026-01-01T00:00:00Z",
        "received_at": "2026-01-01T00:01:00Z",
        "business_date": "2026-01-01",
        "site_timezone": "UTC",
        "origin": "synthetic",
        "schema_version": 1,
        "event_type": "sample.created",
        "payload": {},
    }


def error(code: str = "invalid_field") -> dict[str, Any]:
    return {
        "code": code,
        "correlation_id": "00000000-0000-4000-a000-000000000002",
        "retry": "never",
        "fields": ["event_id"],
    }
