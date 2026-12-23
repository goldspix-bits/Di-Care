"""Prove that the ledger upgrade refuses waste it cannot assign to one unit."""

import json
from collections.abc import Callable

from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError


def verify(admin: Engine, upgrade: Callable[[], None]) -> None:
    """Runs on a database with an undelivered session and labelled lots."""

    def write(event: object, payload: object) -> None:
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            changed = conn.execute(
                text("""UPDATE observation SET payload = CAST(:payload AS jsonb)
                        WHERE event_id = :event"""),
                {"payload": json.dumps(payload), "event": event},
            )
            assert changed.rowcount == 1

    with admin.connect() as conn:
        found = conn.exec_driver_sql("""
            SELECT o.event_id, o.payload, u.lot_id
            FROM session_event e
            JOIN observation o USING (operator_id, event_id)
            JOIN serial_unit u ON (u.operator_id, u.site_id, u.entity_key)
                 = (e.operator_id, e.site_id, e.entity_key) AND u.lot_id IS NOT NULL
            WHERE e.kind = 'cancelled' AND jsonb_array_length(o.payload->'opened') = 1
            LIMIT 1""").one()
    (line,) = found.payload["opened"]
    unnamed = {**line, "lot_id": str(found.lot_id), "quantity": "1"}
    write(found.event_id, {**found.payload, "opened": [unnamed]})
    try:
        upgrade()
    except DBAPIError as error:
        # The full text also quotes the migration, so read the database's message.
        reason = getattr(error.orig, "diag").message_primary
        assert reason.startswith("Waste of a labelled lot names no serial"), reason
    else:
        raise AssertionError("Upgrade deducted a labelled unit without its serial")
    finally:
        write(found.event_id, found.payload)
    with admin.connect() as conn:
        assert conn.exec_driver_sql(
            "SELECT to_regclass('public.stock_movement') IS NULL"
        ).scalar_one()
