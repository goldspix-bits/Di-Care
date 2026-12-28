"""Make many centres and a long history out of the made-up five centres.

Every copy gets numbers of its own, and a copy of earlier weeks gets earlier dates. The
rows come from the application, so their shape is real. Only for an empty test database
that `tools.demo.build` has filled. The rules of the tables are off while it copies.
"""

from collections.abc import Iterable
from typing import Any

from sqlalchemy import Connection, Engine

# Belongs to the operator or to the sign-in, and is the same for every centre.
SHARED = {"operator", "region", "principal", "person_name", "alembic_version"}
# No page of the head office reads these, and they would only fill the disk.
SKIPPED = {
    "event_audit", "event_outbox", "read_audit", "command_receipt", "metric_member",
    "digest_revision", "digest_source", "digest_delivery", "sync_result", "job_lease",
    "bot_phone", "bot_message", "hardware", "hardware_case", "scheme_import", "scheme_row",
    "briefing", "briefing_decision",
}  # fmt: skip
# What a centre has once, whatever the length of its history.
SETUP = {
    "site", "billing_entity", "site_entity", "assignment", "access_request",
    "access_decision", "access_end", "cover_grant", "policy_binding", "centre_loop",
    "centre_station", "asset_meter", "asset_name", "loop_policy", "loop_check",
    "stock_item", "unit_conversion", "kit_recipe", "recipe_component", "service_rate",
    "rate_change", "rate_decision", "reuse_policy", "reuse_decision", "place_setting",
    "place_request", "place_decision", "sync_device", "device_contact", "month_total",
    "step_up_proof", "writer_contact",
}  # fmt: skip
# Text that has to stay unique within the operator or the place.
NAMES = {
    "serial", "normalized_serial", "source_booking_id", "line_ref", "lot_code",
    "local_key", "external_ref", "paper_ref", "source_ref",
}  # fmt: skip


def _tables(conn: Connection) -> dict[str, list[tuple[str, str, str | None]]]:
    """Each table with its columns, their type and the table to which they point."""
    found: dict[str, list[tuple[str, str, str | None]]] = {}
    rows: Iterable[Any] = conn.exec_driver_sql("""
        SELECT c.relname, a.attname, format_type(a.atttypid, NULL),
               (SELECT max(k.confrelid::regclass::text) FROM pg_constraint k
                WHERE k.conrelid = c.oid AND k.contype = 'f'
                  AND k.conkey[cardinality(k.conkey)] = a.attnum)
        FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid
        WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
          AND a.attnum > 0 AND NOT a.attisdropped AND a.attgenerated = ''
          AND a.attidentity = '' ORDER BY 1, a.attnum""")
    for table, column, kind, target in rows:
        found.setdefault(table, []).append((column, kind, target))
    # A table without an operator says something about the whole installation.
    return {
        name: columns
        for name, columns in found.items()
        if name not in SHARED | SKIPPED and "operator_id" in {c for c, _, _ in columns}
    }


def _value(
    column: str, kind: str, target: str | None, mark: str, kept: set[str], days: int
) -> str:
    if column == "operator_id" or target in kept:
        return column
    if column == "booking_id":
        # The database makes this number from the name of the booking.
        return f"(SELECT b.new FROM new_booking b WHERE b.old = {column})"
    if column == "entity_key":
        # Without `entity_id` beside it, this is the only place that names the entity.
        new = f"md5('{mark}' || entity_key)::uuid::text"
        return (
            column
            if days
            else f"CASE entity_key WHEN 'site' THEN 'site' ELSE {new} END"
        )
    if column == "patient_ref" and days:
        # The same patients came in the earlier weeks.
        return column
    if kind == "uuid":
        # A person stays the same person, also where no key says so.
        new = f"md5('{mark}' || {column}::text)::uuid"
        return f"CASE WHEN {column} IN (SELECT id FROM kept_id) THEN {column} ELSE {new} END"
    if kind == "uuid[]":
        return f"(SELECT array_agg(md5('{mark}' || x::text)::uuid) FROM unnest({column}) x)"
    if column in NAMES and kind == "text":
        return f"{column} || '-{mark}'"
    if days and kind in ("timestamp with time zone", "date"):
        moved = f"{column} - interval '{days} days'"
        return f"({moved})::date" if kind == "date" else moved
    if column == "payload" and kind == "jsonb":
        named = f"""CASE WHEN payload ? 'source_booking_id' THEN payload || jsonb_build_object(
            'source_booking_id', payload->>'source_booking_id' || '-{mark}')
            ELSE payload END"""
        if not days:
            return named
        return f"""CASE WHEN payload ? 'service_date' THEN ({named}) || jsonb_build_object(
            'service_date', ((payload->>'service_date')::date - {days})::text)
            ELSE {named} END"""
    return column


def _copy(
    conn: Connection, tables: dict[str, Any], names: Iterable[str], mark: str, days: int
) -> None:
    names = set(names)
    kept = SHARED | (set(tables) - names)
    for name in sorted(names, key=lambda one: (one != "external_booking", one)):
        columns = tables[name]
        chosen = ", ".join(
            _value(column, kind, target, mark, kept, days)
            for column, kind, target in columns
        )
        listed = ", ".join(column for column, _, _ in columns)
        conn.exec_driver_sql(
            f"INSERT INTO public.{name} ({listed})"
            f" SELECT {chosen.replace('%', '%%')} FROM first_{name}"
        )
        if name == "external_booking":
            conn.exec_driver_sql("DROP TABLE IF EXISTS new_booking")
            conn.exec_driver_sql(
                f"""CREATE TEMP TABLE new_booking AS
                    SELECT f.booking_id AS old, b.booking_id AS new
                    FROM first_external_booking f JOIN external_booking b
                      ON b.source_booking_id = f.source_booking_id || '-{mark}'"""
            )
            conn.exec_driver_sql("CREATE INDEX ON new_booking (old)")


def multiply(admin: Engine, centres: int, blocks: int, weeks: int) -> None:
    """`blocks` copies of the history of `weeks`, then copies up to `centres`."""
    for step in ("history", "centres"):
        with admin.begin() as conn:
            run = conn.exec_driver_sql
            run("SET LOCAL session_replication_role = replica")
            run("SET LOCAL synchronous_commit = off")
            run("CREATE TEMP TABLE kept_id ON COMMIT DROP AS SELECT id FROM principal")
            tables = _tables(conn)
            if step == "history":
                # What never moves keeps its number, also where no key names it.
                for name in ("centre_loop", "centre_station", "asset_meter", "site"):
                    key = {"centre_loop": "loop_id", "centre_station": "station_id"}
                    run(f"INSERT INTO kept_id SELECT {key.get(name, 'id')} FROM {name}")
                run("INSERT INTO kept_id SELECT id FROM billing_entity")
                run("INSERT INTO kept_id SELECT id FROM stock_item")
                run("INSERT INTO kept_id SELECT id FROM unit_conversion")
            run("CREATE INDEX ON kept_id (id)")
            run("ANALYZE kept_id")
            names = set(tables) - (SETUP if step == "history" else set())
            for name in names:
                run(f"CREATE TEMP TABLE first_{name} ON COMMIT DROP AS TABLE {name}")
            if step == "history":
                for n in range(1, blocks + 1):
                    _copy(conn, tables, names, f"H{n}", 7 * weeks * n)
                continue
            have: int = run("SELECT count(*) FROM site").scalar_one()
            for n in range(1, centres // have):
                _copy(conn, tables, names, f"C{n}", 0)
    with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.exec_driver_sql("VACUUM ANALYZE")
