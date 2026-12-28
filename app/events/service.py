"""Server-side synthetic command capture and principal-bound receipt lookup."""

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, TypeAlias
from uuid import UUID

from sqlalchemy import Connection, text

from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction

JsonValue: TypeAlias = (
    "None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]"
)
EventWrite: TypeAlias = Callable[[Connection, UUID], None]


class CommandDenied(PermissionError):
    """The caller cannot access this command."""


class CommandConflict(CommandDenied):
    """The authenticated caller changed its request, or a capture key is in use."""


@dataclass(frozen=True)
class Command:
    command_key: UUID
    event_id: UUID
    correlation_id: UUID
    device_id: UUID | None
    sequence: int | None
    event_type: str
    occurred_at: datetime
    payload: dict[str, JsonValue]
    destination: str

    def __post_init__(self) -> None:
        keys: list[object] = [self.command_key, self.event_id, self.correlation_id]
        # Capture without an enrolled device has neither a device nor a sequence.
        if self.device_id is not None or self.sequence is not None:
            keys.append(self.device_id)
            if type(self.sequence) is not int or not 0 < self.sequence < 2**63:
                raise ValueError("Device sequence must be a positive bigint")
        for key in keys:
            if not isinstance(key, UUID) or key.int == 0:
                raise ValueError("Command identifiers must be nonzero UUIDs")
        if self.occurred_at.utcoffset() is None:
            raise ValueError("Occurrence must include a time zone")
        if not all(
            re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", name)
            for name in (self.event_type, self.destination)
        ):
            raise ValueError("Invalid event type or destination")
        if not isinstance(self.payload, dict):
            raise ValueError("Payload must be a JSON object")

    def encode(self) -> tuple[bytes, str]:
        """Hash canonical request fields and snapshot the exact payload to persist."""

        def canonical(value: object) -> str:
            return json.dumps(
                value, sort_keys=True, separators=(",", ":"), allow_nan=False
            )

        payload = canonical(self.payload)
        envelope = canonical(
            {
                "event_id": str(self.event_id),
                "correlation_id": str(self.correlation_id),
                "device_id": str(self.device_id) if self.device_id else None,
                "device_sequence": self.sequence,
                "event_type": self.event_type,
                "occurred_at": self.occurred_at.astimezone(UTC).isoformat(),
                "destination": self.destination,
                "schema_version": 1,
                "payload": json.loads(payload),
            }
        )
        return hashlib.sha256(envelope.encode("utf-8")).digest(), payload


@dataclass(frozen=True)
class Receipt:
    event_id: UUID
    accepted_at: datetime


_ACTIVE = text("SELECT public.scope_active()")
_RESERVE = text("""
    INSERT INTO public.command_receipt
        (operator_id, site_id, entity_id, actor_id, command_key, request_hash, event_id)
    VALUES (:operator, :site, :entity, :actor, :key, :hash, :event)
    ON CONFLICT DO NOTHING
""")
_RECEIPT = text("""
    SELECT event_id, accepted_at, request_hash
    FROM public.command_receipt
    WHERE operator_id = :operator AND command_key = :key
""")
_OBSERVE = text("""
    INSERT INTO public.observation
        (operator_id, event_id, site_id, entity_id, actor_id, event_type, schema_version,
         correlation_id, occurred_at, business_date, site_timezone, payload, device_id, device_sequence)
    SELECT :operator, :event, :site, :entity, :actor, :type, 1,
           :correlation, :occurred, timezone(s.timezone, CAST(:occurred AS timestamptz))::date,
           s.timezone, CAST(:payload AS jsonb),
           CAST(:device AS uuid), CAST(:sequence AS bigint)
    FROM public.site s
    WHERE s.operator_id = :operator AND s.id = :site
    ON CONFLICT DO NOTHING
""")
_SAVED = text("""
    SELECT event_type, occurred_at, payload FROM public.observation
    WHERE event_id = :key
""")
_ENQUEUE = text("""
    INSERT INTO public.event_outbox
        (operator_id, site_id, entity_id, actor_id, event_id, destination)
    VALUES (:operator, :site, :entity, :actor, :event, :destination)
""")
_AUDIT = text("""
    INSERT INTO public.event_audit
        (operator_id, site_id, entity_id, actor_id, command_key, action, decision)
    VALUES (:operator, :site, :entity, :actor, :key, :action, :decision)
""")


def _scope_params(binding: Binding, key: UUID) -> dict[str, UUID | None]:
    scope = binding.scope
    return dict(
        operator=scope.operator_id,
        site=scope.site_id,
        entity=scope.entity_id,
        actor=scope.principal_id,
        key=key,
    )


def _audit_denial(
    access: Access, subject: str, binding: Binding, key: UUID, action: str
) -> None:
    # Only a verified subject with a current assignment can attribute an audit row.
    # A supplied binding for another actor must never generate a row in that actor's name.
    try:
        access.read(subject, binding, "context.select")
    except PermissionError:
        return
    with scoped_transaction(access.engine, binding.scope) as conn:
        conn.execute(
            _AUDIT,
            dict(**_scope_params(binding, key), action=action, decision="denied"),
        )


def submit(
    access: Access,
    subject: str,
    binding: Binding,
    command: Command,
    write: EventWrite | None = None,
) -> Receipt:
    """Commit once and return the same redacted receipt on an identical retry.

    A trusted domain callback may write on the supplied connection. It runs
    only for newly accepted commands and shares their rollback. It must never
    commit, take ownership of the connection, or perform external effects.
    """
    checksum, payload = command.encode()
    params = dict(
        **_scope_params(binding, command.command_key),
        hash=checksum,
        event=command.event_id,
        type=command.event_type,
        correlation=command.correlation_id,
        occurred=command.occurred_at,
        payload=payload,
        device=command.device_id,
        sequence=command.sequence,
        destination=command.destination,
    )
    try:
        access.read(subject, binding, "events.submit")
        with scoped_transaction(access.engine, binding.scope) as conn:
            # A conflicting reservation waits for its writer. READ COMMITTED then
            # sees the committed receipt in the subsequent statement if it is ours.
            inserted = conn.execute(_RESERVE, params).rowcount == 1
            row = conn.execute(_RECEIPT, params).one_or_none()
            if row is None:
                raise CommandDenied
            if row.request_hash != checksum:
                raise CommandConflict
            if inserted:
                if conn.execute(_OBSERVE, params).rowcount != 1:
                    # The access may have ended after the reservation.
                    if not conn.scalar(_ACTIVE):
                        raise CommandDenied
                    raise CommandConflict
                if write is not None:
                    write(conn, command.event_id)
                conn.execute(_ENQUEUE, params)
            conn.execute(
                _AUDIT,
                dict(
                    **params,
                    action="submit",
                    decision="accepted" if inserted else "replayed",
                ),
            )
            return Receipt(row.event_id, row.accepted_at)
    except PermissionError:
        _audit_denial(access, subject, binding, command.command_key, "submit")
        raise


def read_saved(
    conn: Connection, key: UUID
) -> tuple[str, datetime, dict[str, Any]] | None:
    """The type, time and content of an event, on the caller's scoped transaction.

    A receipt belongs to one person. What was saved belongs to the place.
    """
    row = conn.execute(_SAVED, {"key": key}).one_or_none()
    return None if row is None else (row.event_type, row.occurred_at, row.payload)


def read_receipt(access: Access, subject: str, binding: Binding, key: UUID) -> Receipt:
    """Return only the principal's event reference and the original acceptance time."""
    params = _scope_params(binding, key)
    try:
        access.read(subject, binding, "events.read")
        with scoped_transaction(access.engine, binding.scope) as conn:
            row = conn.execute(_RECEIPT, params).one_or_none()
            if row is None:
                raise CommandDenied
            conn.execute(_AUDIT, dict(**params, action="read", decision="redacted"))
            return Receipt(row.event_id, row.accepted_at)
    except PermissionError:
        _audit_denial(access, subject, binding, key, "read")
        raise
