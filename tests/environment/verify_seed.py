"""Run inside the disposable Compose network with the app image's dependencies."""

import os

import psycopg

from tools.seed.__main__ import request


def main() -> None:
    url = os.environ["DATABASE_URL"].replace(
        "postgresql+psycopg://", "postgresql://", 1
    )
    with psycopg.connect(url, connect_timeout=5) as connection:
        assert connection.execute(
            "SELECT version FROM contract_version"
        ).fetchall() == [(1,)]
        assert connection.execute(
            "SELECT operator_id, local_key FROM demo.patient ORDER BY operator_id"
        ).fetchall() == [("operator-a", "patient-1"), ("operator-b", "patient-1")]
        assert connection.execute(
            "SELECT operator_id, local_key, site_key FROM demo.entity ORDER BY 1, 2"
        ).fetchall() == [
            ("operator-a", "entity-1", "site-1"),
            ("operator-a", "entity-2", "site-1"),
            ("operator-b", "entity-1", "site-1"),
        ]

    stores = request("/stores")["stores"]
    assert len(stores) == 1
    endpoint = f"/stores/{stores[0]['id']}"
    models = request(f"{endpoint}/authorization-models")["authorization_models"]
    assert len(models) == 1
    authorization_model_id = models[0]["id"]

    tuples = request(f"{endpoint}/read", {"consistency": "HIGHER_CONSISTENCY"})[
        "tuples"
    ]
    avery = "user:6eab261a-6fc6-4779-bd00-000000000001"
    blair = "user:6eab261a-6fc6-4779-bd00-000000000002"
    assert len(tuples) == 6
    assert {
        (row["key"]["user"], row["key"]["relation"], row["key"]["object"])
        for row in tuples
    } == {
        (avery, "member", "operator:operator-a"),
        (avery, "member", "site:operator-a/site-1"),
        (avery, "member", "entity:operator-a/entity-1"),
        (blair, "member", "operator:operator-b"),
        (blair, "member", "site:operator-b/site-1"),
        (blair, "member", "entity:operator-b/entity-1"),
    }

    for resource, allowed in [
        ("entity:operator-a/entity-1", True),
        ("entity:operator-a/entity-2", False),
        ("entity:operator-b/entity-1", False),
    ]:
        result = request(
            f"{endpoint}/check",
            {
                "authorization_model_id": authorization_model_id,
                "tuple_key": {"user": avery, "relation": "member", "object": resource},
                "consistency": "HIGHER_CONSISTENCY",
            },
        )
        assert result["allowed"] is allowed
    print(
        "Verified migrated database, fixture keys, six exact grants and real OpenFGA decisions."
    )


if __name__ == "__main__":
    main()
