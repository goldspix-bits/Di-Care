"""Print what each operator can see here, and how the outside answers.

This runs inside an API container, with the database rights of the application.
DATABASE names the application database.
"""

import errno
import json
import os
import socket
from uuid import UUID

import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.identity.scope import Scope, scoped_transaction

A, B, SITE, X, GRANT = (UUID(int=i) for i in (1, 2, 3, 5, 7))
AVERY, BLAIR = (UUID(f"6eab261a-6fc6-4779-bd00-00000000000{n}") for n in (1, 2))
CERTS = "http://oidc:8080/realms/di-care-demo/protocol/openid-connect/certs"


def seen() -> dict[str, dict[str, list[object]]]:
    runtime = create_engine(
        make_url(os.environ["DATABASE_URL"]).set(database=os.environ["DATABASE"]),
        connect_args={"options": "-c role=scope_reader"},
    )
    found: dict[str, dict[str, list[object]]] = {}
    for scope in (Scope(A, AVERY, SITE, X, GRANT), Scope(B, BLAIR, SITE, X, GRANT)):
        mine = found[str(scope.operator_id)] = {}
        with scoped_transaction(runtime, scope) as conn:
            tables = conn.scalars(
                text("""
                    SELECT c.relname FROM pg_class c
                    JOIN pg_attribute a ON a.attrelid = c.oid
                    WHERE c.relnamespace = 'public'::regnamespace
                      AND c.relkind IN ('r', 'p', 'v', 'm')
                      AND a.attname = 'operator_id'
                      AND has_table_privilege(c.oid, 'SELECT')
                    ORDER BY 1""")
            ).all()
            for table in tables:
                rows, foreign, digest = conn.execute(
                    text(f"""
                        SELECT count(*), count(*) FILTER (WHERE operator_id <> :mine),
                               md5(string_agg(t::text, '' ORDER BY t::text COLLATE "C"))
                        FROM public.{table} t"""),
                    {"mine": scope.operator_id},
                ).one()
                assert foreign == 0, (table, foreign)
                mine[table] = [rows, digest]
        assert mine["observation"][0], "This operator sees nothing"
    return found


def keys() -> list[list[str]]:
    """The keys that the login service signs with now."""
    listed = httpx.get(CERTS, timeout=10).raise_for_status().json()["keys"]
    return sorted([key["kid"], key["n"]] for key in listed)


def outside() -> dict[str, object]:
    with open("/proc/net/route", encoding="ascii") as routes:
        way_out = any(line.split()[1] == "00000000" for line in list(routes)[1:])
    # An address that is reserved for examples, so nobody ever gets this.
    with socket.socket() as connection:
        connection.settimeout(2)
        try:
            connection.connect(("192.0.2.1", 443))
            answer = "connected"
        except OSError as error:
            answer = errno.errorcode.get(error.errno or 0, "waiting")
    return {"way_out": way_out, "answer": answer}


if __name__ == "__main__":
    print(json.dumps({"seen": seen(), "keys": keys(), "outside": outside()}))
