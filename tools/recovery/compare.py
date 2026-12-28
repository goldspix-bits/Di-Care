"""Facts about a database that must be the same after a restore."""

import copy
import hashlib
import json
import re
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
    # The exact text, for backups that have no "rules" yet.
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
    "triggers": """SELECT pg_get_triggerdef(oid) || tgenabled::text AS line
        FROM pg_trigger WHERE NOT tgisinternal""",
    "constraints": f"""SELECT c.conrelid::regclass::text || ' ' || c.conname || ' '
            || pg_get_constraintdef(c.oid) || ' ' || c.convalidated AS line
        FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace
        WHERE {_SPACE}""",
}
# Rules that PostgreSQL may word differently after a restore. See `plain`.
_WORDED = {
    "rules": """SELECT concat_ws(chr(31), p.schemaname, p.tablename, p.policyname,
            p.permissive, p.roles::text, p.cmd, coalesce(p.qual, 'none'),
            coalesce(p.with_check, 'none')) AS line
        FROM pg_policies p""",
    # A view that does not ask who is reading shows everybody's rows.
    "views": f"""SELECT c.oid::regclass::text || ' ' || pg_get_userbyid(c.relowner) || ' '
            || coalesce(array_to_string(c.reloptions, ','), '') || ' '
            || pg_get_viewdef(c.oid) AS line
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('v', 'm') AND {_SPACE}""",
}
_PIECE = re.compile(r"""'(?:[^']|'')*'|"(?:[^"]|"")*"|[()]|[^'"()]+""")
_BEFORE = re.compile(r"(?:^|\b(AND|OR))\s*$")
_AFTER = re.compile(r"^\s*(?:(AND|OR)\b|$)")
_OTHER = re.compile(r"\b(?:SELECT|WITH|VALUES|CASE|WHEN|NOT|BETWEEN)\b")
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
        " AND starts_at <= '{at}' AND '{at}' < expires_at"
        # Cover also needs its own grant and the access that it came from.
        " AND (delegated_from IS NULL OR EXISTS (SELECT FROM public.assignment o"
        " JOIN public.cover_grant c ON (c.operator_id, c.assignment_id)"
        " = (assignment.operator_id, assignment.id)"
        " WHERE (o.operator_id, o.id)"
        " = (assignment.operator_id, assignment.delegated_from)"
        " AND o.revoked_at IS NULL AND c.revoked_at IS NULL"
        " AND o.starts_at <= '{at}' AND '{at}' < o.expires_at"
        " AND c.starts_at <= '{at}' AND '{at}' < c.ends_at)))",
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


def plain(rule: str) -> str:
    """The rule without brackets around a part of the same chain of ANDs or ORs.

    PostgreSQL leaves these out when it reads its own text again. All other brackets
    can change who may read a row, so they stay.
    """
    stack: list[list[Any]] = [[]]
    for piece in _PIECE.findall(rule):
        if piece == "(":
            stack.append([])
        elif piece == ")" and len(stack) > 1:
            group = stack.pop()
            stack[-1].append(group)
        else:
            stack[-1].append(piece)
    while len(stack) > 1:
        group = stack.pop()
        stack[-1] += ["(", *group]
    return _written(stack[0])


def _written(group: list[Any]) -> str:
    parts = []
    for place, part in enumerate(group):
        if isinstance(part, str):
            parts.append(part)
            continue
        before = _BEFORE.search(_text(group, place - 1))
        after = _AFTER.search(_text(group, place + 1))
        beside = {found[1] for found in (before, after) if found and found[1]}
        inner = _written(part)
        same = before and after and len(beside) == 1 and _chain(part) == beside
        parts.append(inner if same else f"({inner})")
    return "".join(parts)


def _text(group: list[Any], place: int) -> str:
    """The words beside a group. Another group or a quoted text is no operator."""
    if not 0 <= place < len(group):
        return ""
    part = group[place]
    return part if isinstance(part, str) and part[0] not in "'\"" else "?"


def _chain(group: list[Any]) -> set[str]:
    """The operators that join the parts of a group, if it holds nothing else."""
    words = " ? ".join(_text(group, place) for place in range(len(group)))
    return set() if _OTHER.search(words) else set(re.findall(r"\b(?:AND|OR)\b", words))


def _meaning(rows: list[Any]) -> list[Any]:
    lines = sorted(plain(row["line"]) for row in rows)
    return [len(lines), hashlib.sha256("\0".join(lines).encode()).hexdigest()]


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
            + list(_WORDED.values())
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
        "access": digests(_ACCESS)
        | {name: _meaning(found) for name, found in zip(_WORDED, rows)},
        "totals": {
            name: {f"{r['operator']} {r['name']}": r["value"] for r in found}
            for name, found in zip(kept, rows, strict=True)
        },
    }


def comparable(expected: Any, found: Any) -> tuple[Any, Any, list[str]]:
    """Leave out what an older version did not record, and name it.

    Rules and totals have fixed names, so a name that is only in `found` is new here.
    A table or a sequence that is only there is a difference and stays. The exact text
    of the policies only counts for a backup that has nothing better.
    """
    expected, found = copy.deepcopy(expected), copy.deepcopy(found)
    skipped = []
    for database, part in found.items():
        saved = expected.get(database, {})
        for section in ("access", "totals"):
            for name in sorted(part[section].keys() - saved.get(section, {}).keys()):
                del part[section][name]
                skipped.append(f"{database}.{section}.{name}")
        if "rules" in part["access"]:
            for side in (part, saved):
                side["access"].pop("policies", None)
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
