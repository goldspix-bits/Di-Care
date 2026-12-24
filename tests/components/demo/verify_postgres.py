"""Build the demonstration on an empty database, with one past week."""

from sqlalchemy import Engine

from tools.demo.build import build


def verify(admin: Engine, runtime: Engine, role: str) -> None:
    said: list[str] = []
    build(admin, runtime, role, said.append, weeks=1)
    assert said[-1] == "Five made-up centres are ready."
    with admin.connect() as conn:

        def count(sql: str) -> int:
            found: int = conn.exec_driver_sql(sql).scalar_one()
            return found

        assert count("SELECT count(DISTINCT site_id) FROM care_session") == 5
        # The past was moved to its dates, and nothing lies in the future.
        assert count("SELECT count(DISTINCT business_date) FROM observation") >= 6
        assert count("SELECT count(*) FROM observation WHERE occurred_at > now()") == 0
        assert (
            count(
                """SELECT count(*) FROM observation
               WHERE business_date <> timezone(site_timezone, occurred_at)::date"""
            )
            == 0
        )
        assert (
            count("SELECT count(*) FROM observation WHERE origin <> 'synthetic'") == 0
        )
        assert count("SELECT count(*) FROM loop_hold WHERE site_id IS NOT NULL") >= 1
        # Nobody keeps the right that only the preparation needed.
        assert (
            count(f"SELECT has_table_privilege('{role}', 'kit_recipe', 'INSERT')::int")
            == 0
        )
    try:
        build(admin, runtime, role, said.append)
    except RuntimeError:
        pass
    else:
        raise AssertionError("The demonstration was built over existing data")
    print("Verified five made-up centres that the application itself wrote.")
