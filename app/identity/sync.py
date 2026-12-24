"""Publish approved assignments to the relationship service.

Run `python -m app.identity.sync` after every change of assignments, with the
database login that provisions them. It never runs inside the application. With
`--every`, it goes on and also publishes what administrators change on the screen.
"""

import argparse
import json
import os
import time
from pathlib import Path
from typing import Any, NoReturn

import httpx
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.identity.relationships import Relationships, Tuple, connect, plan

MODEL = Path(__file__).with_name("model.json")


class SyncFailed(RuntimeError):
    pass


def create_store(client: httpx.Client, url: str, name: str) -> Relationships:
    """Create a dedicated store with the shipped model. Put the result in the settings."""
    store = _post(client, url + "/stores", {"name": name})["id"]
    model = _post(
        client,
        f"{url}/stores/{store}/authorization-models",
        json.loads(MODEL.read_text(encoding="utf-8")),
    )["authorization_model_id"]
    return Relationships(url=url, store=store, model=model)


def synchronize(engine: Engine, client: httpx.Client, settings: Relationships) -> int:
    """Make the store match the assignments and mark them. Returns those it skipped."""
    definitions = json.loads(MODEL.read_text(encoding="utf-8"))["type_definitions"]
    (roles,) = (d["relations"] for d in definitions if d["type"] == "scope")
    with engine.begin() as conn:
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended('policy-sync', 0))")
        )
        rows = conn.execute(
            text("""
                SELECT b.*, a.revoked_at IS NULL AND a.expires_at > now() AS usable
                FROM public.policy_binding b
                JOIN public.assignment a
                  ON (a.operator_id, a.id) = (b.operator_id, b.assignment_id)
                ORDER BY b.operator_id, b.assignment_id FOR UPDATE OF b""")
        ).all()
        if not rows:
            # More likely the wrong database than a centre without any grant.
            raise SyncFailed("No assignment found. Nothing was changed")
        usable = [row for row in rows if row.usable and row.relation in roles]
        wanted = {(r.tuple_user, r.relation, r.tuple_ref) for r in usable}
        writes, deletes = plan(wanted, _read(client, settings))
        # Remove first. A crash then leaves too few relationships, never too many.
        for kind, changes in (("deletes", deletes), ("writes", writes)):
            for start in range(0, len(changes), 50):
                _post(
                    client,
                    f"{settings.url}/stores/{settings.store}/write",
                    {
                        "authorization_model_id": settings.model,
                        kind: {
                            "tuple_keys": [
                                dict(user=user, relation=relation, object=target)
                                for user, relation, target in changes[
                                    start : start + 50
                                ]
                            ]
                        },
                    },
                )
        if _read(client, settings) != wanted:
            raise SyncFailed("The store does not match the assignments")
        done = {(row.operator_id, row.assignment_id) for row in usable}
        for row in rows:
            _mark(conn, row, settings.model if (row[0], row[1]) in done else None)
    return sum(1 for row in rows if row.usable and row.relation not in roles)


def _mark(conn: Connection, row: Any, model: str | None) -> None:
    marked = conn.execute(
        text("""
            UPDATE public.policy_binding
            SET sync_state = CASE WHEN CAST(:model AS text) IS NULL THEN 'stale'
                                  ELSE 'synced' END,
                model_version = :model, synced_at = now()
            WHERE operator_id = :operator AND assignment_id = :assignment"""),
        dict(model=model, operator=row.operator_id, assignment=row.assignment_id),
    )
    if marked.rowcount != 1:
        raise SyncFailed("This login may not provision assignments")


def _read(client: httpx.Client, settings: Relationships) -> set[Tuple]:
    found: set[Tuple] = set()
    token = ""
    while True:
        page = _post(
            client,
            f"{settings.url}/stores/{settings.store}/read",
            {
                "page_size": 100,
                "continuation_token": token,
                "consistency": "HIGHER_CONSISTENCY",
            },
        )
        for item in page["tuples"]:
            key = item["key"]
            if not key["object"].startswith("scope:"):
                raise SyncFailed("The store holds other data. Use a dedicated store")
            found.add((key["user"], key["relation"], key["object"]))
        token = page["continuation_token"]
        if not token:
            return found


def _post(client: httpx.Client, url: str, body: object) -> Any:
    try:
        return client.post(url, json=body).raise_for_status().json()
    except (httpx.HTTPError, ValueError) as error:
        raise SyncFailed(f"The relationship service failed: {error}") from None


def keep(
    engine: Engine, client: httpx.Client, settings: Relationships, every: int
) -> NoReturn:
    """Try again after a failure. Until then, new access waits and an end still counts."""
    while True:
        try:
            synchronize(engine, client, settings)
        except (SyncFailed, SQLAlchemyError) as error:
            # Without the statement, which may hold details of the database.
            print(f"Not published, trying again: {type(error).__name__}", flush=True)
        time.sleep(every)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.identity.sync")
    parser.add_argument(
        "--create-store", metavar="URL", help="create a store and print its settings"
    )
    parser.add_argument(
        "--every", type=int, metavar="SECONDS", help="go on, once in this many seconds"
    )
    options = parser.parse_args()
    if options.every is not None and options.every < 1:
        parser.error("--every needs at least one second")
    with connect(timeout=10) as client:
        if options.create_store:
            created = create_store(client, options.create_store.rstrip("/"), "di-care")
            print(created.model_dump_json(indent=2))
            return
        config = json.loads(Path(os.environ["DI_CARE_IDENTITY_CONFIG"]).read_bytes())
        settings = Relationships.model_validate(config["relationships"])
        engine = create_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)
        if options.every:
            keep(engine, client, settings, options.every)
        skipped = synchronize(engine, client, settings)
    print("Relationships match the assignments.")
    if skipped:
        print(f"{skipped} assignments have no relation in the model and stay unusable.")


if __name__ == "__main__":
    main()
