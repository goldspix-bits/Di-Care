import json
import os
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

import psycopg

STORE_NAME = "di-care-demo"
ACTORS = (
    ("6eab261a-6fc6-4779-bd00-000000000001", "operator-a"),
    ("6eab261a-6fc6-4779-bd00-000000000002", "operator-b"),
)
# Both operators reuse the same site, patient and entity keys.
OPERATORS = ("operator-a", "operator-b")
SITES = (("operator-a", "site-1"), ("operator-b", "site-1"))
PATIENTS = (
    ("operator-a", "patient-1", "site-1"),
    ("operator-b", "patient-1", "site-1"),
)
ENTITIES = (
    ("operator-a", "entity-1", "site-1"),
    ("operator-a", "entity-2", "site-1"),
    ("operator-b", "entity-1", "site-1"),
)


def request(path: str, data: dict[str, Any] | None = None) -> Any:
    url = os.environ["OPENFGA_URL"].rstrip("/") + path
    body = json.dumps(data).encode() if data is not None else None
    with urlopen(
        Request(url, data=body, headers={"Content-Type": "application/json"}),
        timeout=10,
    ) as response:
        return json.load(response)


def seed_database(connection: psycopg.Connection[Any]) -> None:
    schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    connection.execute(schema)
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO demo.operator VALUES (%s) ON CONFLICT DO NOTHING",
            [(operator,) for operator in OPERATORS],
        )
        cursor.executemany(
            "INSERT INTO demo.actor VALUES (%s, %s) ON CONFLICT DO NOTHING", ACTORS
        )
        cursor.executemany(
            "INSERT INTO demo.site VALUES (%s, %s) ON CONFLICT DO NOTHING", SITES
        )
        cursor.executemany(
            "INSERT INTO demo.patient VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            PATIENTS,
        )
        cursor.executemany(
            "INSERT INTO demo.entity VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            ENTITIES,
        )


def seed_relationships() -> tuple[str, str]:
    # The disposable stack owns exactly one OpenFGA store.
    stores = request("/stores")["stores"]
    if stores and (len(stores) != 1 or stores[0]["name"] != STORE_NAME):
        raise ValueError("OpenFGA must be a dedicated demo instance")
    store = stores[0] if stores else request("/stores", {"name": STORE_NAME})
    endpoint = f"/stores/{store['id']}"
    models = request(f"{endpoint}/authorization-models")["authorization_models"]
    if len(models) > 1:
        raise ValueError("The demo store must have exactly one model")
    if models:
        model_id = models[0]["id"]
    else:
        resource_types = ("operator", "site", "entity")
        model = request(
            f"{endpoint}/authorization-models",
            {
                "schema_version": "1.1",
                "type_definitions": [
                    {"type": "user"},
                    *[
                        {
                            "type": resource_type,
                            "relations": {"member": {"this": {}}},
                            "metadata": {
                                "relations": {
                                    "member": {
                                        "directly_related_user_types": [
                                            {"type": "user"}
                                        ]
                                    }
                                }
                            },
                        }
                        for resource_type in resource_types
                    ],
                ],
            },
        )
        model_id = model["authorization_model_id"]
    tuples = [
        {"user": f"user:{actor}", "relation": "member", "object": resource}
        for actor, operator in ACTORS
        for resource in (
            f"operator:{operator}",
            f"site:{operator}/site-1",
            f"entity:{operator}/entity-1",
        )
    ]
    request(
        f"{endpoint}/write",
        {
            "authorization_model_id": model_id,
            "writes": {"tuple_keys": tuples, "on_duplicate": "ignore"},
        },
    )
    return str(store["id"]), str(model_id)


def main() -> None:
    if os.getenv("DI_CARE_DEMO_SEED") != "1":
        raise SystemExit("Run the fixture seed from the disposable Compose project")
    url = os.environ["DATABASE_URL"].replace(
        "postgresql+psycopg://", "postgresql://", 1
    )
    with psycopg.connect(url, connect_timeout=5) as connection:
        # Serialise concurrent demo seeds, including store and model creation.
        connection.execute("SELECT pg_advisory_xact_lock(1471064316)")
        seed_database(connection)
        store, model = seed_relationships()
    print(f"Seed complete. OpenFGA store={store} model={model}")


if __name__ == "__main__":
    main()
