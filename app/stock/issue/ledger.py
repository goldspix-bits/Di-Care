"""Stock effects of session outcomes, posted on the caller's transaction."""

from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.finance.contracts.pricing import ServiceDisposition
from app.identity.scope import Scope
from app.sessions.contracts import OpenedSupply
from app.sessions.lifecycle import Refused

_LOCK_SERIAL = text("""
    SELECT id, serial, lot_id, owner, state, version, max_uses, patient_ref
    FROM public.serial_unit WHERE normalized_serial = :serial
    -- One that left and came back has an older row as well.
    ORDER BY (state = 'SENT'), created_at DESC LIMIT 1 FOR UPDATE
""")
_USES = text("""
    SELECT count(*) AS uses, (array_agg(u.patient_ref))[1] AS patient,
           coalesce(bool_or(c.state = 'started'), false) AS in_use
    FROM public.serial_use u
    JOIN public.care_session c
      ON (c.operator_id, c.site_id, c.entity_key, c.id)
         = (u.operator_id, u.site_id, u.entity_key, u.session_id)
    WHERE u.serial_id = :serial
""")
_SET_STATE = text("""
    UPDATE public.serial_unit SET state = :state, version = version + 1
    WHERE id = :serial AND version = :version
""")
_LOTS = text("""
    SELECT l.id, l.item_id, l.expiry, EXISTS (
        SELECT FROM public.serial_unit s
        WHERE (s.operator_id, s.site_id, s.entity_key, s.lot_id)
              = (l.operator_id, l.site_id, l.entity_key, l.id)) AS labelled
    FROM public.stock_lot l WHERE l.id = ANY(:lots)
""")
_MOVE = text("""
    INSERT INTO public.stock_movement
        (operator_id, site_id, entity_id, event_id, line, kind, lot_id, qty_signed,
         session_id, source_ref, serial_id, actor_id)
    VALUES (:operator, :site, :entity, :event, :line, :kind, :lot, :quantity,
            :session, :source, :serial, :actor)
""")


def lock_serial(conn: Connection, serial: str) -> tuple[Any, Any] | None:
    """Return the locked unit and its accepted uses. Lock the session first."""
    unit = conn.execute(_LOCK_SERIAL, {"serial": serial}).one_or_none()
    if unit is None:
        return None
    # A separate statement, so uses committed while this waited are visible.
    return unit, conn.execute(_USES, {"serial": unit.id}).one()


def set_serial_state(conn: Connection, unit: Any, state: str) -> None:
    changed = conn.execute(
        _SET_STATE, {"serial": unit.id, "state": state, "version": unit.version}
    )
    if changed.rowcount != 1:
        raise Refused(409, "serial_changed", ("serial",), "after_refresh")


def lock_lots(conn: Connection, scope: Scope, lots: Iterable[UUID]) -> None:
    """Hold off labelling. Lock the session first, then lots, then serials."""
    for lot in sorted(set(lots)):
        conn.execute(
            text("SELECT public.lock_stock_lot(:operator, :site, :entity, :lot)"),
            dict(
                operator=scope.operator_id,
                site=scope.site_id,
                entity=str(scope.entity_id) if scope.entity_id else "site",
                lot=lot,
            ),
        )


def read_lots(conn: Connection, lots: list[UUID]) -> dict[UUID, Any]:
    return {row.id: row for row in conn.execute(_LOTS, {"lots": lots})}


def post(
    conn: Connection,
    scope: Scope,
    session_id: UUID,
    event_id: UUID,
    movements: list[tuple[str, UUID, Decimal, UUID, UUID | None]],
) -> None:
    """Deduct each (kind, lot, positive quantity, source, labelled unit) once."""
    if movements:
        conn.execute(
            _MOVE,
            [
                dict(
                    operator=scope.operator_id,
                    site=scope.site_id,
                    entity=scope.entity_id,
                    actor=scope.principal_id,
                    event=event_id,
                    session=session_id,
                    line=line,
                    kind=kind,
                    lot=lot,
                    quantity=-quantity,
                    source=source,
                    serial=serial,
                )
                for line, (kind, lot, quantity, source, serial) in enumerate(
                    movements, 1
                )
            ],
        )


class LedgerStock:
    """The stock port backed by accepted uses and movements."""

    def ownership(
        self, conn: Connection, scope: Scope, session_id: UUID
    ) -> ServiceDisposition | None:
        row = conn.execute(
            text("""SELECT s.owner, u.use_no FROM public.serial_use u
                JOIN public.serial_unit s
                  ON (s.operator_id, s.site_id, s.entity_key, s.id)
                     = (u.operator_id, u.site_id, u.entity_key, u.serial_id)
                WHERE u.session_id = :session
                ORDER BY u.created_at LIMIT 1"""),
            {"session": session_id},
        ).one_or_none()
        # The first one decides. Billing is told when it was replaced.
        return None if row is None else ownership_of(row.owner, row.use_no)

    def used_at(
        self, conn: Connection, scope: Scope, session_id: UUID
    ) -> datetime | None:
        return conn.execute(
            text("""SELECT max(o.occurred_at) FROM public.serial_use u
                JOIN public.observation o
                  ON (o.operator_id, o.event_id) = (u.operator_id, u.event_id)
                WHERE u.session_id = :session"""),
            {"session": session_id},
        ).scalar_one_or_none()

    def waste(
        self,
        conn: Connection,
        scope: Scope,
        session_id: UUID,
        event_id: UUID,
        opened: tuple[OpenedSupply, ...],
    ) -> None:
        if not opened:
            return
        lock_lots(conn, scope, [line.lot_id for line in opened])
        lots = read_lots(conn, [line.lot_id for line in opened])
        patient: UUID = conn.execute(
            text("SELECT patient_ref FROM public.care_session WHERE id = :session"),
            {"session": session_id},
        ).scalar_one()
        issued: set[UUID] = set()
        units: dict[UUID, UUID] = {}
        for line in opened:
            lot = lots.get(line.lot_id)
            if lot is None or lot.item_id != line.item_id:
                raise Refused(422, "unknown_lot", ("opened",))
            if lot.labelled and line.serial is None:
                raise Refused(422, "serial_required", ("opened",))
        # One lock order for every command, whatever order the lines came in.
        for line in sorted(opened, key=lambda line: line.serial or ""):
            if line.serial is None:
                continue
            found = lock_serial(conn, line.serial)
            if found is None or found[0].lot_id != line.lot_id:
                raise Refused(422, "unknown_serial", ("opened",))
            unit, history = found
            if (unit.patient_ref or history.patient) not in (None, patient):
                raise Refused(409, "wrong_patient", ("opened",))
            if history.in_use or unit.state != "AVAILABLE":
                raise Refused(409, "serial_unavailable", ("opened",), "after_refresh")
            set_serial_state(conn, unit, "DISCARDED")
            units[line.line_id] = unit.id
            if history.uses:
                issued.add(line.line_id)
        # A unit used before left stock on its first use.
        post(
            conn,
            scope,
            session_id,
            event_id,
            [
                (
                    "waste",
                    line.lot_id,
                    Decimal(line.quantity),
                    line.line_id,
                    units.get(line.line_id),
                )
                for line in opened
                if line.line_id not in issued
            ],
        )


def ownership_of(owner: str, use_no: int) -> ServiceDisposition:
    if owner == "BYO":
        return ServiceDisposition.BYO
    return ServiceDisposition.FIRST if use_no == 1 else ServiceDisposition.REPEAT
