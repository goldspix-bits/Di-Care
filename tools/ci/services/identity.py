"""Run via stdin inside a disposable Compose API container."""

import os
import secrets
import sys
from contextlib import contextmanager
from dataclasses import replace
from typing import Iterator
from uuid import UUID

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from app.identity.scope import Scope, scoped_transaction

A, B, SITE, OTHER, X, Y, GRANT, TEMP, EXPIRED, FUTURE, REVOKED, REGION = (
    UUID(int=i) for i in range(1, 13)
)
AVERY = UUID("6eab261a-6fc6-4779-bd00-000000000001")
BLAIR = UUID("6eab261a-6fc6-4779-bd00-000000000002")
PRIMARY = Scope(A, AVERY, SITE, X, GRANT)
SITE_ONLY = Scope(A, AVERY, SITE, None, UUID(int=13))
SECOND = Scope(B, BLAIR, SITE, X, GRANT)
COVER = Scope(A, BLAIR, SITE, X, TEMP)

OBSERVATION = """INSERT INTO observation (operator_id,event_id,site_id,entity_id,actor_id,
    event_type,schema_version,correlation_id,occurred_at,business_date,site_timezone,payload)
    VALUES (%s,%s,%s,%s,%s,'demo',1,%s,now(),current_date,'UTC','{}')"""
BATCH = """INSERT INTO import_batch (operator_id,id,site_id,entity_id,actor_id,
    source,source_date,schema_version,checksum)
    VALUES (%s,%s,%s,%s,%s,'demo',current_date,1,%s)"""


@contextmanager
def denied(code: str | None = None) -> Iterator[None]:
    try:
        yield
    except PermissionError:
        assert code is None
    except DBAPIError as error:
        assert code and getattr(error.orig, "sqlstate", None) == code
    else:
        raise AssertionError("Expected denial")


_OWNED = """
    SELECT format('ALTER %%s %%s OWNER TO ', CASE c.relkind WHEN 'v' THEN 'VIEW'
               WHEN 'S' THEN 'SEQUENCE' ELSE 'TABLE' END, c.oid::regclass)
    FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace
      AND c.relkind IN ('r', 'p', 'v', 'S') AND NOT EXISTS (
          SELECT FROM pg_depend d WHERE d.classid = 'pg_class'::regclass
            AND d.objid = c.oid AND d.deptype IN ('a', 'i', 'e') AND c.relkind = 'S')
    UNION ALL
    SELECT format('ALTER ROUTINE %%s OWNER TO ', p.oid::regprocedure)
    FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND NOT EXISTS (
        SELECT FROM pg_depend d WHERE d.classid = 'pg_proc'::regclass
          AND d.objid = p.oid AND d.deptype = 'e')
"""


@contextmanager
def plain_owner(admin: Engine) -> Iterator[str]:
    """Let an ordinary login own the schema for a while, as on a hosted database.

    A superuser passes every rule about rows. This owner does not, so that a migration
    or a function that forgets the rules finds nothing. Yields the name of the login.
    """
    name = f"plain_owner_{secrets.token_hex(4)}"

    def give(owner: str) -> None:
        with admin.begin() as conn:
            for row in conn.exec_driver_sql(_OWNED, ()).all():
                conn.exec_driver_sql(f"{row[0]}{owner}")

    with admin.begin() as conn:
        first: str = conn.exec_driver_sql(
            "SELECT quote_ident(current_user)"
        ).scalar_one()
        conn.exec_driver_sql(f"CREATE ROLE {name} NOLOGIN NOSUPERUSER NOBYPASSRLS")
        conn.exec_driver_sql(f"GRANT ALL ON SCHEMA public TO {name}")
    try:
        give(name)
        yield name
    finally:
        give(first)
        with admin.begin() as conn:
            conn.exec_driver_sql(f"DROP OWNED BY {name}; DROP ROLE {name}")


def seed(conn: Connection) -> None:
    conn.exec_driver_sql("""
        GRANT EXECUTE ON FUNCTION public.scope_active() TO scope_reader;
        GRANT SELECT ON operator, region, site, billing_entity, site_entity,
            principal, observation, import_batch, import_row TO scope_reader;
        GRANT INSERT ON observation, import_batch, import_row TO scope_reader;
    """)
    for operator, actor in ((A, AVERY), (B, BLAIR)):
        run = conn.exec_driver_sql
        run("INSERT INTO operator VALUES (%s)", (operator,))
        run("INSERT INTO region VALUES (%s,%s,'north')", (operator, REGION))
        for site in [SITE, OTHER] if operator == A else [SITE]:
            run(
                "INSERT INTO site VALUES (%s,%s,%s,%s,'UTC')",
                (operator, site, REGION, str(site)),
            )
        for entity in (X, Y):
            run(
                "INSERT INTO billing_entity VALUES (%s,%s,%s)",
                (operator, entity, str(entity)),
            )
            run("INSERT INTO site_entity VALUES (%s,%s,%s)", (operator, SITE, entity))
        for person in [AVERY, BLAIR] if operator == A else [BLAIR]:
            run(
                "INSERT INTO principal VALUES (%s,%s,'demo',%s)",
                (operator, person, str(person)),
            )
        run(
            """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,'capture','v1',
            now()-interval '1 day',now()+interval '1 day')""",
            (operator, GRANT, actor, SITE, X),
        )
        run(
            """INSERT INTO observation (operator_id,event_id,site_id,entity_id,actor_id,
            event_type,schema_version,correlation_id,occurred_at,business_date,site_timezone,payload)
            SELECT %s,%s,%s,id,%s,'demo',1,%s,now(),current_date,'UTC','{}'
            FROM billing_entity WHERE operator_id=%s AND id=%s""",
            (operator, GRANT, SITE, actor, GRANT, operator, X),
        )
    run(OBSERVATION, (A, Y, SITE, Y, AVERY, Y))
    run(
        """INSERT INTO assignment VALUES (%s,%s,%s,%s,NULL,'capture','v1',
        now()-interval '1 day',now()+interval '1 day')""",
        (A, SITE_ONLY.assignment_id, AVERY, SITE),
    )
    for grant, start, end, revoked, parent in (
        (TEMP, -1, 1, False, GRANT),
        (EXPIRED, -2, -1, False, None),
        (FUTURE, 1, 2, False, None),
        (REVOKED, -1, 1, True, None),
    ):
        run(
            """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,'capture','v1',
            now()+%s*interval '1 day',now()+%s*interval '1 day',
            CASE WHEN %s THEN now() END,%s)""",
            (A, grant, BLAIR, SITE, X, start, end, revoked, parent),
        )


def seed_captures(engine: Engine) -> None:
    for scope in (PRIMARY, SITE_ONLY):
        with scoped_transaction(engine, scope) as conn:
            key = scope.assignment_id
            fields = (A, key, SITE, scope.entity_id, AVERY)
            if scope == SITE_ONLY:
                conn.exec_driver_sql(OBSERVATION, (*fields, key))
            conn.exec_driver_sql(BATCH, (*fields, bytes(32)))
            conn.exec_driver_sql(
                "INSERT INTO import_row VALUES (%s,%s,1,'{}')", (A, key)
            )


def check_entity_boundary(engine: Engine) -> None:
    # Same principal, operator and site. Only the selected grant differs.
    for scope, other in ((SITE_ONLY, PRIMARY), (PRIMARY, SITE_ONLY)):
        fields = (A, TEMP, SITE, other.entity_id, AVERY)
        for sql, params in (
            (OBSERVATION, (*fields, TEMP)),
            (BATCH, (*fields, bytes(32))),
            ("INSERT INTO import_row VALUES (%s,%s,2,'{}')", (A, other.assignment_id)),
        ):
            with denied("42501"), scoped_transaction(engine, scope) as conn:
                conn.exec_driver_sql(sql, params)
            with engine.connect() as conn:
                assert not conn.scalar(text("SELECT public.scope_active()"))
                assert conn.scalar(text("SELECT count(*) FROM import_row")) == 0


def check_reads(engine: Engine) -> None:
    with engine.connect() as conn:
        pid = conn.scalar(text("SELECT pg_backend_pid()"))
        assert conn.scalar(
            text("""SELECT NOT rolsuper AND NOT rolbypassrls
            AND current_user = session_user AND current_user = 'scope_reader'
            FROM pg_roles WHERE rolname=current_user""")
        )
        for table in (
            "operator",
            "region",
            "site",
            "billing_entity",
            "site_entity",
            "principal",
            "observation",
            "import_batch",
            "import_row",
        ):
            assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0
    for scope in (PRIMARY, SITE_ONLY, SECOND, COVER):
        with scoped_transaction(engine, scope) as conn:
            assert conn.scalar(text("SELECT pg_backend_pid()")) == pid
            assert conn.execute(
                text("SELECT operator_id,site_id,entity_id FROM observation")
            ).all() == [(scope.operator_id, SITE, scope.entity_id)]
            batch_id = SITE_ONLY.assignment_id if scope == SITE_ONLY else GRANT
            expected = [] if scope == SECOND else [(A, batch_id)]
            assert (
                conn.execute(text("SELECT operator_id,id FROM import_batch")).all()
                == expected
            )
            assert (
                conn.execute(text("SELECT operator_id,batch_id FROM import_row")).all()
                == expected
            )
            assert conn.execute(text("SELECT operator_id,id FROM principal")).all() == [
                (scope.operator_id, scope.principal_id)
            ]
            for table in ("operator", "region", "site"):
                assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == 1
            for table in ("billing_entity", "site_entity"):
                assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == (
                    0 if scope == SITE_ONLY else 1
                )
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM observation")) == 0
    for bad in (
        replace(PRIMARY, operator_id=B),
        replace(PRIMARY, site_id=OTHER),
        replace(PRIMARY, entity_id=Y),
        replace(PRIMARY, entity_id=None),
        replace(SITE_ONLY, entity_id=X),
        replace(PRIMARY, principal_id=BLAIR),
        *(replace(COVER, assignment_id=g) for g in (EXPIRED, FUTURE, REVOKED)),
    ):
        with denied(), scoped_transaction(engine, bad):
            raise AssertionError("Invalid scope")


def check_writes(engine: Engine, admin: Engine) -> None:
    params = (A, TEMP, SITE, X, AVERY, bytes(32))
    with denied(), scoped_transaction(admin, PRIMARY):
        raise AssertionError("Privileged login")
    with denied("23503"), admin.begin() as conn:
        conn.exec_driver_sql("INSERT INTO site_entity VALUES (%s,%s,%s)", (B, OTHER, Y))
    for invalid in (
        (B, TEMP, SITE, X, BLAIR, bytes(32)),
        (A, TEMP, SITE, Y, AVERY, bytes(32)),
        (A, TEMP, SITE, X, BLAIR, bytes(32)),
    ):
        with denied("42501"), scoped_transaction(engine, PRIMARY) as conn:
            conn.exec_driver_sql(BATCH, params)
            conn.exec_driver_sql(BATCH, invalid)
        with engine.connect() as conn:
            assert not conn.scalar(text("SELECT public.scope_active()"))
        with admin.connect() as conn:
            assert conn.execute(
                text("SELECT operator_id,id FROM import_batch ORDER BY id")
            ).all() == [(A, GRANT), (A, SITE_ONLY.assignment_id)]
    with scoped_transaction(engine, PRIMARY) as conn:
        conn.exec_driver_sql(BATCH, params)
        conn.exec_driver_sql("INSERT INTO import_row VALUES (%s,%s,1,'{}')", (A, TEMP))
        assert conn.execute(
            text("SELECT batch_id FROM import_row ORDER BY batch_id")
        ).all() == [(GRANT,), (TEMP,)]
    with scoped_transaction(engine, SECOND) as conn:
        assert conn.scalar(text("SELECT count(*) FROM import_row")) == 0
    with scoped_transaction(engine, COVER) as conn:
        with admin.begin() as other:
            other.exec_driver_sql(
                "UPDATE assignment SET revoked_at=now() WHERE operator_id=%s AND id=%s",
                (A, GRANT),
            )
        assert conn.scalar(text("SELECT count(*) FROM observation")) == 0
    with denied(), scoped_transaction(engine, PRIMARY):
        raise AssertionError("Revoked assignment")


def main() -> None:
    source = make_url(os.environ["DATABASE_URL"])
    assert source.host == "postgres" and source.database == "di_care"
    restored = sys.argv[1] == "restored"
    password = secrets.token_hex(24)
    url = source.set(database="scope_restore" if restored else "scope_upgrade")
    with create_engine(source, isolation_level="AUTOCOMMIT").connect() as conn:
        if not restored:
            conn.exec_driver_sql(
                "CREATE ROLE scope_reader LOGIN NOSUPERUSER NOBYPASSRLS"
            )
            conn.exec_driver_sql("CREATE DATABASE scope_upgrade")
            conn.exec_driver_sql("CREATE DATABASE scope_restore")
        conn.exec_driver_sql(f"ALTER ROLE scope_reader PASSWORD '{password}'")
    admin = create_engine(url)
    runtime = create_engine(
        url.set(username="scope_reader", password=password), pool_size=1, max_overflow=0
    )
    if not restored:
        os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
        cfg = Config("alembic.ini")
        command.upgrade(cfg, "0003")
        command.downgrade(cfg, "0002")
        with admin.connect() as conn:
            assert conn.scalar(text("SELECT version FROM contract_version")) == 1
            assert conn.scalar(text("SELECT to_regclass('public.site')")) is None
        command.upgrade(cfg, "0003")
        with admin.begin() as conn:
            seed(conn)
        seed_captures(runtime)
    check_reads(runtime)
    check_entity_boundary(runtime)
    print(
        f"Verified site-only and entity-specific read and insert isolation on {url.database}."
    )
    if restored:
        check_writes(runtime, admin)
    print(f"Verified assignment isolation on {url.database}.")


if __name__ == "__main__":
    main()
