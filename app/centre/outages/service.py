"""Take an asset out of service and return it. Neither one releases a loop."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app.centre.outages.contracts import (
    Fault,
    FaultList,
    FaultRequest,
    FaultResult,
    ReturnRequest,
)
from app.events.service import JsonValue
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.sessions.contracts import CommandReceipt
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command

# A start on this station waits, and then sees the fault.
_STATION = text("""
    SELECT 1 FROM public.centre_station WHERE station_id = :station FOR UPDATE
""")
_OPEN = text("""
    INSERT INTO public.asset_fault
        (operator_id, site_id, entity_id, id, asset_id, station_id, reason, owner_id,
         due_at, actor_id)
    VALUES (:operator, :site, :entity, :event, :asset, :station, :reason, :owner,
            :due, :actor)
""")
_LOCK = text("""
    SELECT owner_id, return_event_id FROM public.asset_fault WHERE id = :fault FOR UPDATE
""")
_RETURN = text("""
    UPDATE public.asset_fault SET return_event_id = :event WHERE id = :fault
""")
_LIST = text("""
    SELECT id AS fault_id, asset_id, station_id, reason, owner_id, due_at, opened_at
    FROM public.asset_fault WHERE return_event_id IS NULL ORDER BY due_at, id
""")


@dataclass(frozen=True)
class Changed:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: FaultResult
    created: bool


def faulty(conn: Connection) -> set[UUID]:
    """Stations in this scope that are out of service."""
    return set(
        conn.scalars(
            text("""SELECT station_id FROM public.asset_fault
                    WHERE return_event_id IS NULL AND station_id IS NOT NULL""")
        )
    )


def _run(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    name: str,
    at: datetime,
    payload: dict[str, JsonValue],
    write: Callable[[Connection], None],
    fault_id: UUID | None,
) -> Changed:
    receipt, created = run_command(
        access, subject, binding, key, name, at, payload, write
    )
    return Changed(
        FaultResult(
            receipt=CommandReceipt(
                event_id=receipt.event_id, accepted_at=receipt.accepted_at
            ),
            fault_id=fault_id or receipt.event_id,
        ),
        created,
    )


def open_fault(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    asset_id: UUID,
    request: FaultRequest,
) -> Changed:
    access.read(subject, binding, "fault.open")
    scope = binding.scope

    def write(conn: Connection) -> None:
        if request.station_id is not None:
            found = conn.scalar(_STATION, {"station": request.station_id})
            if found is None:
                raise Refused(404, "unknown_station")
        # Only people who can be seen in this scope. The key below checks again.
        if not conn.scalar(
            text("SELECT EXISTS (SELECT FROM public.principal WHERE id = :owner)"),
            {"owner": request.owner_id},
        ):
            raise Refused(422, "unknown_owner", ("owner_id",))
        try:
            conn.execute(
                _OPEN,
                dict(
                    operator=scope.operator_id,
                    site=scope.site_id,
                    entity=scope.entity_id,
                    event=key,
                    asset=asset_id,
                    station=request.station_id,
                    reason=request.reason,
                    owner=request.owner_id,
                    due=request.due_at,
                    actor=scope.principal_id,
                ),
            )
        except IntegrityError as exc:
            if getattr(exc.orig, "sqlstate", None) == "23505":
                raise Refused(409, "already_out_of_service") from exc
            raise

    payload = {"asset_id": str(asset_id), **request.model_dump(mode="json")}
    return _run(
        access, subject, binding, key, "asset.out", request.observed_at, payload,
        write, None,
    )  # fmt: skip


def return_asset(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    fault_id: UUID,
    request: ReturnRequest,
) -> Changed:
    access.read(subject, binding, "fault.return")
    # People who release loops can also return an asset for an absent owner. Ask
    # now, so that no database lock waits for the relationship service.
    decides = access.policy.allows(binding, "loop.release") is True

    def write(conn: Connection) -> None:
        row = conn.execute(_LOCK, {"fault": fault_id}).one_or_none()
        if row is None:
            raise Refused(404, "not_found")
        if row.return_event_id is not None:
            raise Refused(409, "already_returned", retry="after_refresh")
        if row.owner_id != binding.scope.principal_id and not decides:
            raise Refused(403, "not_the_owner")
        conn.execute(_RETURN, {"event": key, "fault": fault_id})

    payload = {"fault_id": str(fault_id), **request.model_dump(mode="json")}
    return _run(
        access, subject, binding, key, "asset.returned", request.returned_at, payload,
        write, fault_id,
    )  # fmt: skip


def read_faults(access: Access, subject: str, binding: Binding) -> FaultList:
    access.read(subject, binding, "fault.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        rows = conn.execute(_LIST).mappings().all()
    return FaultList(faults=tuple(Fault(**row) for row in rows))
