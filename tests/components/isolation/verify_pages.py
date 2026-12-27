"""Ask every page as another operator who holds every right. Only the data protects.

The list of pages comes from the application itself. The first operator asks the same
pages, so that a page which shows nothing to anybody does not count as closed.
"""

import re
from datetime import date
from pathlib import Path
from time import time
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.identity.access import Binding
from app.identity.oidc import Identity, Settings
from app.identity.routes import create_identity_app
from app.identity.sessions import Session, Sessions
from tools.ci.services.identity import AVERY, BLAIR, PRIMARY, SECOND, A

SHAPE = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
# These belong to the sign-in, and show no record of a place.
OWN = {"/api/v1/auth/unlock", "/api/v1/me/contexts", "/api/v1/me/places"}


class Everything:
    """The worst case: every role may do everything."""

    def permits(self, role: str, action: str) -> bool:
        return True

    def allows(self, binding: Binding, action: str) -> bool:
        return True


def _numbers(
    admin: Engine, today: date
) -> tuple[set[str], list[str], dict[str, set[str]]]:
    """Numbers that only the first operator has, one of each record, and its codes."""
    with admin.connect() as conn:

        def run(sql: str, params: tuple[Any, ...] = ()) -> Any:
            return conn.exec_driver_sql(sql, params)

        columns = run("""
            SELECT c.table_name, c.column_name FROM information_schema.columns c
            JOIN information_schema.tables t USING (table_schema, table_name)
            WHERE c.table_schema = 'public' AND c.data_type = 'uuid'
              AND t.table_type = 'BASE TABLE' AND EXISTS (
                SELECT FROM information_schema.columns o
                WHERE (o.table_schema, o.table_name, o.column_name)
                      = ('public', c.table_name, 'operator_id'))
            ORDER BY 1, 2""").all()
        mine: set[str] = set()
        others: set[str] = set()
        some: dict[str, None] = {}
        for table, column in columns:
            sql = f"SELECT DISTINCT {column}::text FROM {table} WHERE operator_id "
            found: list[str] = (
                run(sql + "= %s AND " + column + " IS NOT NULL", (A,)).scalars().all()
            )
            others |= set(run(sql + "<> %s", (A,)).scalars()) - {None}
            mine |= set(found)
            # An address names a record by its own number or by that of its event.
            if column in ("id", "event_id"):
                some |= dict.fromkeys(found[:1])
        codes: dict[str, set[str]] = {
            name: set(run(f"SELECT {column}::text FROM {table} WHERE operator_id = %s LIMIT 5", (A,)).scalars())
            for name, table, column in (
                ("serial", "serial_unit", "serial"),
                ("code", "stock_lot", "lot_code"),
                ("service_date", "import_batch", "source_date"),
            )
        }  # fmt: skip
    mine -= others
    assert len(mine) > 100
    return mine, [n for n in some if n in mine], codes


def verify(admin: Engine, runtime: Engine) -> None:
    rights = Path("db/grants/application.sql").read_text(encoding="utf-8")
    with admin.begin() as conn:
        # The rights of a real installation, and nothing beyond them.
        conn.exec_driver_sql(rights.replace("{role}", str(runtime.url.username)))
    with admin.connect() as conn:
        today: date = conn.exec_driver_sql("SELECT current_date").scalar_one()
    mine, some, codes = _numbers(admin, today)
    people = {
        name: Binding(subject=str(person), role="manager", scope=scope)
        for name, person, scope in (
            ("first", AVERY, PRIMARY),
            ("second", BLAIR, SECOND),
        )
    }
    settings = Settings(
        issuer="https://id.example", client_id="demo", origin="https://app.example",
        local_demo=False, bindings=tuple(people.values()),
    )  # fmt: skip
    # The people of this database belong to the issuer "demo".
    settings = settings.model_copy(update={"issuer": "demo"})
    app = create_identity_app(settings, runtime, policy=Everything())
    routes = {
        path: [p for p in methods["get"].get("parameters", []) if p.get("required")]
        for path, methods in app.openapi()["paths"].items()
        if "get" in methods and path.startswith("/api/v1/") and path not in OWN
    }
    assert len(routes) > 45

    def values(parameter: dict[str, Any]) -> list[str]:
        name, kind = parameter["name"], parameter["schema"]
        if kind.get("format") == "uuid":
            fixed = {"operator_id": str(A), "site_id": str(PRIMARY.site_id)}
            return [fixed[name]] if name in fixed else some
        if kind.get("format") == "date":
            return sorted({str(today), *codes["service_date"]})
        if kind.get("type") == "integer":
            return ["1"]
        return sorted(codes.get(name, {"x"}) or {"x"})

    def ask(client: TestClient, path: str) -> list[tuple[int, str]]:
        parameters = routes[path]
        # One parameter runs through its values, and the others keep their first.
        lists = [values(p) for p in parameters]
        longest = max((len(v) for v in lists), default=1)
        answers = []
        for n in range(longest):
            url, query = path, {}
            for parameter, choice in zip(parameters, lists, strict=True):
                value = choice[min(n, len(choice) - 1)]
                if parameter["in"] == "path":
                    url = url.replace("{" + parameter["name"] + "}", value)
                elif parameter["in"] == "query":
                    query[parameter["name"]] = value
            answer = client.get(url, params=query)
            answers.append((answer.status_code, answer.text))
        return answers

    shown: dict[str, dict[str, bool]] = {}
    for name, binding in people.items():
        session = Session(Identity(binding.subject, time() + 3600), binding)
        with (
            patch.object(Sessions, "current", return_value=session),
            TestClient(
                app, base_url=settings.origin, raise_server_exceptions=False
            ) as client,
        ):
            for path in routes:
                answers = ask(client, path)
                # The database refuses some reads to other roles, whatever the service says.
                broken = [
                    text
                    for status, text in answers
                    if status >= 500 and "identity_unavailable" not in text
                ]
                assert not broken, (name, path, broken[0][:300])
                seen = {n for _, text in answers for n in SHAPE.findall(text)}
                if name == "second":
                    assert not seen & mine, (path, sorted(seen & mine)[:3])
                shown.setdefault(path, {})[name] = any(
                    s == 200 for s, _ in answers
                ) and bool(seen & mine)
    silent = sorted(p for p, by in shown.items() if not by["first"])
    print(
        f"Verified {len(routes)} pages as another operator, with {len(some)} numbers of the "
        f"first one. {len(routes) - len(silent)} of them show such a number to its owner."
        + (f" The others: {', '.join(silent)}." if silent else "")
    )
