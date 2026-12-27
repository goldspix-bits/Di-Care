"""Facts about a database that must be the same after a restore."""

import copy
import json
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime
from typing import Any

Query = Callable[[Sequence[str]], list[list[Any]]]

_USER = "NOT IN ('pg_catalog', 'information_schema') AND {0} NOT LIKE 'pg_toast%'"
_TABLES = f"""SELECT quote_ident(schemaname) || '.' || quote_ident(tablename) AS name
    FROM pg_tables WHERE schemaname {_USER.format("schemaname")} ORDER BY 1"""
_SEQUENCES = f"""SELECT quote_ident(schemaname) || '.' || quote_ident(sequencename) AS name,
        last_value AS value
    FROM pg_sequences WHERE schemaname {_USER.format("schemaname")} ORDER BY 1"""
_SPACE = f"n.nspname {_USER.format('n.nspname')}"

# Everything that decides who may read or change a row, one line for each rule.
_ACCESS = {
    "row_security": f"""SELECT c.oid::regclass::text || ' ' || c.relrowsecurity || ' '
            || c.relforcerowsecurity || ' ' || pg_get_userbyid(c.relowner) AS line
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('r', 'p', 'v', 'm', 'S') AND {_SPACE}""",
    "policies": "SELECT p::text AS line FROM pg_policies p",
    "table_grants": f"""SELECT c.oid::regclass::text || ' ' || a.grantee::regrole::text
            || ' ' || a.privilege_type || ' ' || a.is_grantable AS line
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace,
            aclexplode(c.relacl) a WHERE {_SPACE}""",
    "column_grants": f"""SELECT c.oid::regclass::text || ' ' || t.attname || ' '
            || a.grantee::regrole::text || ' ' || a.privilege_type AS line
        FROM pg_attribute t JOIN pg_class c ON c.oid = t.attrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(t.attacl) a
        WHERE {_SPACE}""",
    "function_grants": f"""SELECT p.oid::regprocedure::text || ' '
            || coalesce(a.grantee::regrole::text, 'default') AS line
        FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
        LEFT JOIN LATERAL aclexplode(p.proacl) a ON true WHERE {_SPACE}""",
    "functions": f"""SELECT pg_get_functiondef(p.oid) || pg_get_userbyid(p.proowner) AS line
        FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE p.prokind IN ('f', 'p') AND {_SPACE}""",
    # A view that does not ask who is reading shows everybody's rows.
    "views": f"""SELECT c.oid::regclass::text || ' ' || pg_get_userbyid(c.relowner) || ' '
            || coalesce(array_to_string(c.reloptions, ','), '') || ' '
            || pg_get_viewdef(c.oid) AS line
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('v', 'm') AND {_SPACE}""",
    "triggers": """SELECT pg_get_triggerdef(oid) || tgenabled::text AS line
        FROM pg_trigger WHERE NOT tgisinternal""",
    "constraints": f"""SELECT c.conrelid::regclass::text || ' ' || c.conname || ' '
            || pg_get_constraintdef(c.oid) || ' ' || c.convalidated AS line
        FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace
        WHERE {_SPACE}""",
}
# Figures that a person can check. The digests above already cover every row. After a
# change of its meaning, a figure needs a new name, because backups keep the old one.
_TOTALS = {
    "sessions": ("care_session", "state", "count(*)"),
    "stock": ("stock_movement", "kind", "sum(qty_signed)"),
    "open_holds": ("loop_hold", "(release_event_id IS NULL)", "count(*)"),
    "invoices": ("invoice_fact", "'all'", "count(*)"),
    "metric_runs": ("metric_run", "'all'", "count(*)"),
    "access_in_force": (
        "assignment",
        "relation",
        "count(*) FILTER (WHERE revoked_at IS NULL"
        " AND starts_at <= '{at}' AND '{at}' < expires_at)",
    ),
    "serial_uses": ("serial_use", "capture", "count(*)"),
    "stock_decisions": ("adjustment_decision", "verdict", "count(*)"),
    "open_tasks": ("handover_task", "(closed_event_id IS NULL)", "count(*)"),
    "expenses_by_currency": (
        "expense",
        "state || ' ' || currency",
        "sum(amount_minor)",
    ),
    "digests": ("digest_revision", "freshness", "count(*)"),
    "audit": ("event_audit", "decision", "count(*)"),
    "read_audit": ("read_audit", "decision", "count(*)"),
}
# What earlier versions recorded under these names. Their tables are still compared.
_RETIRED = {"access", "expenses"}


def _digest(rows: str, column: str) -> str:
    """Hash each row first, so that large tables stay within limits."""
    return f"""SELECT count(*) AS rows, encode(sha256(convert_to(coalesce(string_agg(
            line, '' ORDER BY line COLLATE "C"), ''), 'UTF8')), 'hex') AS digest
        FROM (SELECT encode(sha256(convert_to({column}, 'UTF8')), 'hex') AS line
              FROM {rows}) AS hashed"""


def facts(query: Query, at: str) -> dict[str, Any]:
    """`query` runs statements in one session and returns the rows of each.

    `at` is the moment of the backup. Access is counted as of then, also in a copy
    that is restored much later.
    """
    moment = datetime.fromisoformat(at).isoformat()
    listed, sequences = query([_TABLES, _SEQUENCES])
    tables = [row["name"] for row in listed]
    kept = {k: v for k, v in _TOTALS.items() if f"public.{v[0]}" in tables}
    rows = iter(
        query(
            [_digest(f"{table} AS t", "t::text") for table in tables]
            + [_digest(f"({sql}) AS rule", "rule.line") for sql in _ACCESS.values()]
            + [
                f"SELECT operator_id AS operator, ({group})::text AS name,"
                f" ({value.format(at=moment)})::text AS value FROM public.{table} GROUP BY 1, 2"
                for table, group, value in kept.values()
            ]
        )
    )

    def digests(names: Iterable[str]) -> dict[str, list[Any]]:
        return {n: [row["rows"], row["digest"]] for n, (row,) in zip(names, rows)}

    return {
        "sequences": {row["name"]: row["value"] for row in sequences},
        "tables": digests(tables),
        "access": digests(_ACCESS),
        "totals": {
            name: {f"{r['operator']} {r['name']}": r["value"] for r in found}
            for name, found in zip(kept, rows, strict=True)
        },
    }


def comparable(expected: Any, found: Any) -> tuple[Any, Any, list[str]]:
    """Leave out what an older version did not record, and name it.

    Rules and totals have fixed names, so a name that is only in `found` is new here.
    A table or a sequence that is only there is a difference and stays.
    """
    expected, found = copy.deepcopy(expected), copy.deepcopy(found)
    skipped = []
    for database, part in found.items():
        saved = expected.get(database, {})
        for section in ("access", "totals"):
            for name in sorted(part[section].keys() - saved.get(section, {}).keys()):
                del part[section][name]
                skipped.append(f"{database}.{section}.{name}")
        for name in _RETIRED - part["totals"].keys():
            saved.get("totals", {}).pop(name, None)
    return expected, found, skipped


def differences(expected: Any, found: Any, path: str = "") -> list[str]:
    """The name of every fact that is missing, added or changed."""
    if isinstance(expected, dict) and isinstance(found, dict):
        names = []
        for key in sorted(expected.keys() | found.keys()):
            here = f"{path}.{key}" if path else str(key)
            if key not in expected or key not in found:
                names.append(here)
            else:
                names += differences(expected[key], found[key], here)
        return names
    same = json.dumps(expected, sort_keys=True) == json.dumps(found, sort_keys=True)
    return [] if same else [path]
