"""No row of another operator, site or entity shows, in any table that the service reads.

The list of tables comes from the database, so a new table is checked without a change
here. Every added row is taken back at the end.
"""

from collections.abc import Sequence
from dataclasses import astuple
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, create_engine
from sqlalchemy.exc import DBAPIError

from app.identity.scope import Scope, scoped_transaction
from tools.ci.services.identity import (
    BLAIR,
    EXPIRED,
    OTHER,
    PRIMARY,
    REVOKED,
    SECOND,
    SITE,
    A,
    X,
    Y,
)

ELSEWHERE = UUID(int=99_999)
# What a scope may see beyond its own site and entity, and why.
WIDER = {
    "operator": "its own operator",
    "region": "the regions of its operator",
    "principal": "the people of its operator",
    "billing_entity": "the entity of its assignment",
    "site_entity": "the entity of its assignment",
    "site": "the site of its assignment",
}
_TABLES = """
    SELECT c.relname, c.relkind = 'v' AS view, c.relrowsecurity AND c.relforcerowsecurity AS closed,
           has_table_privilege(%s, c.oid, 'INSERT') AS writes,
           ARRAY(SELECT a.attname::text FROM pg_attribute a
                 WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
                   AND a.attgenerated = '' ORDER BY a.attnum) AS columns,
           ARRAY(SELECT a.attname::text FROM pg_attribute a
                 WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
                   AND a.attgenerated = '' AND a.atttypid = 'uuid'::regtype) AS ids
    FROM pg_class c
    WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'v', 'm', 'p')
      AND has_any_column_privilege(%s, c.oid, 'SELECT')
    ORDER BY c.relname"""


def _choose(conn: Connection, scope: Scope | None) -> None:
    keys = scope.keys() if scope else {}
    for name in (
        "operator_id",
        "principal_id",
        "site_id",
        "entity_id",
        "assignment_id",
    ):
        value = keys.get(name)
        shown = "" if scope is None else "site" if value is None else str(value)
        conn.exec_driver_sql("SELECT set_config(%s, %s, true)", (f"care.{name}", shown))


def _others(table: Any) -> list[dict[str, UUID | None]]:
    """The same row at another operator, at another site and for other entities."""
    changes: list[dict[str, UUID | None]] = [{"operator_id": ELSEWHERE}]
    if "site_id" in table.columns:
        changes.append({"site_id": OTHER})
    if "entity_id" in table.columns:
        changes += [{"entity_id": Y}, {"entity_id": None}]
    return changes


def _copy(
    table: Any, change: dict[str, UUID | None], mark: str
) -> tuple[str, list[Any]]:
    values: list[str] = []
    params: list[Any] = []
    for name in table.columns:
        if name in change:
            values.append("%s::uuid")
            params.append(change[name])
        elif name in table.ids and name not in ("operator_id", "site_id", "entity_id"):
            # Equal numbers stay equal, and never meet those that exist.
            values.append(f"md5(%s || t.{name}::text)::uuid")
            params.append(mark)
        else:
            values.append(f"t.{name}")
    return (
        f"INSERT INTO public.{table.relname} ({', '.join(table.columns)}) "
        f"SELECT {', '.join(values)} FROM pattern_{table.relname} t",
        params,
    )


def _foreign(table: Any, scope: Scope) -> tuple[str, list[Any]]:
    """Counts what lies outside the scope, as far as the table can tell."""
    keys = [k for k in ("operator_id", "site_id", "entity_id") if k in table.columns]
    if table.view and "entity_key" in table.columns:
        keys.append("entity_key")
    wanted = {**scope.keys(), "entity_key": str(scope.entity_id or "site")}
    tests = " OR ".join(f"t.{k} IS DISTINCT FROM %s" for k in keys)
    values = [wanted[k] for k in keys]
    if table.relname == "transfer_leg":
        # Both ends of a transfer see it, and nobody else.
        tests = f"""({tests}) AND (t.operator_id, t.other_site_id, t.other_entity_id)
            IS DISTINCT FROM (%s::uuid, %s::uuid, %s::uuid)"""
        values += [wanted[k] for k in ("operator_id", "site_id", "entity_id")]
    return f"SELECT count(*) FROM public.{table.relname} t WHERE {tests}", values


def verify(admin: Engine, runtime: Engine) -> None:
    login = str(runtime.url.username)
    with admin.connect() as conn:

        def run(sql: str, params: Sequence[Any] = ()) -> Any:
            return conn.exec_driver_sql(sql, tuple(params))

        tables = [
            t for t in run(_TABLES, (login, login)).all() if "operator_id" in t.columns
        ]
        assert len(tables) > 80
        assert not [t.relname for t in tables if not t.view and not t.closed]
        run("SET LOCAL session_replication_role = replica")
        empty, single, tried = [], [], 0
        for table in tables:
            if table.view:
                continue
            own = [
                k for k in ("operator_id", "site_id", "entity_id") if k in table.columns
            ]
            keys = PRIMARY.keys()
            run(
                f"""CREATE TEMP TABLE pattern_{table.relname} ON COMMIT DROP AS
                    SELECT * FROM public.{table.relname} t
                    ORDER BY {" + ".join(f"(t.{k} IS NOT DISTINCT FROM %s)::int" for k in own)}
                    DESC LIMIT 1""",
                [keys[k] for k in own],
            )
            run(
                f"UPDATE pattern_{table.relname} SET "
                + ", ".join(f"{k} = %s" for k in own),
                [keys[k] for k in own],
            )
            run(f'GRANT SELECT ON pattern_{table.relname} TO "{login}"')
            if not run(f"SELECT count(*) FROM pattern_{table.relname}").scalar_one():
                empty.append(table.relname)
                continue
            added = 0
            for n, change in enumerate(_others(table)):
                try:
                    with conn.begin_nested():
                        run(*_copy(table, change, f"seen{n}"))
                    added += 1
                except DBAPIError as error:
                    state = getattr(error.orig, "sqlstate", None)
                    # One row for each operator or period, or a rule about the entity.
                    assert state in ("23505", "23P01", "23514", "23502"), (
                        table.relname,
                        str(error),
                    )
            if not added:
                single.append(table.relname)

        # Reading: only the own scope shows. Without one, or after its end, nothing does.
        run(f'SET LOCAL ROLE "{login}"')
        _choose(conn, PRIMARY)
        assert run("SELECT public.scope_active()").scalar_one()
        leaks = {}
        for table in tables:
            sql, params = _foreign(table, PRIMARY)
            if table.relname in WIDER:
                sql, params = (
                    f"SELECT count(*) FROM public.{table.relname} WHERE operator_id <> %s",
                    [A],
                )
            if found := run(sql, params).scalar_one():
                leaks[table.relname] = found
        assert not leaks, leaks
        ended = [None] + [
            Scope(A, BLAIR, SITE, X, grant) for grant in (EXPIRED, REVOKED)
        ]
        for scope in (*ended, Scope(ELSEWHERE, *astuple(PRIMARY)[1:5])):
            _choose(conn, scope)
            shown = {
                t.relname
                for t in tables
                if run(f"SELECT EXISTS (SELECT FROM public.{t.relname})").scalar_one()
            }
            assert not shown, (scope, shown)

        # Writing: nobody adds a row for another scope, whatever the service sends.
        _choose(conn, PRIMARY)
        for table in tables:
            if table.view or not table.writes or table.relname in empty:
                continue
            for n, change in enumerate(_others(table)):
                try:
                    with conn.begin_nested():
                        run(*_copy(table, change, f"sent{n}"))
                except DBAPIError as error:
                    state = getattr(error.orig, "sqlstate", None)
                    assert state == "42501", (table.relname, change, str(error)[:300])
                    tried += 1
                else:
                    raise AssertionError(f"Wrote {change} into {table.relname}")
        conn.rollback()

    # One connection in turns: the next person sees nothing of the one before.
    alone = create_engine(runtime.url, pool_size=1, max_overflow=0)

    def seen(scope: Scope) -> dict[str, int]:
        with scoped_transaction(alone, scope) as conn:
            return {
                t.relname: conn.exec_driver_sql(
                    f"SELECT count(*) FROM public.{t.relname}"
                ).scalar_one()
                for t in tables
            }

    try:
        first, second = seen(PRIMARY), seen(SECOND)
        with alone.connect() as conn:
            for table in tables:
                left: bool = conn.exec_driver_sql(
                    f"SELECT EXISTS (SELECT FROM public.{table.relname})"
                ).scalar_one()
                assert not left, table.relname
        assert (seen(PRIMARY), seen(SECOND)) == (first, second)
        assert first != second
    finally:
        alone.dispose()
    print(
        f"Verified {len(tables)} tables and views against other operators, sites and "
        f"entities, with {tried} refused writes."
        + (f" Without a row: {', '.join(empty)}." if empty else "")
        + (f" Without a copy: {', '.join(single)}." if single else "")
    )
