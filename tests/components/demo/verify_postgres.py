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
    # The weekly report of an installation counts no synthetic session. A real one
    # with a verified scan answers yes, for its own week only.
    with admin.connect() as conn, conn.begin() as work:
        run = conn.exec_driver_sql
        run("ALTER TABLE observation ALTER COLUMN origin DROP EXPRESSION")
        run("SET LOCAL session_replication_role = replica")
        found = run(
            """SELECT e.event_id, date_trunc('week', e.observed_at AT TIME ZONE 'UTC')
                   ::date AS week
               FROM session_event e JOIN serial_use u ON u.operator_id = e.operator_id
                   AND u.session_id = e.session_id
               WHERE e.kind = 'completed' AND u.capture = 'barcode' LIMIT 1"""
        ).one_or_none()
        assert found is not None, "No scanned session to look at"
        asked = "SELECT usage_scanned(%s)"
        assert run(asked, (found[1],)).scalar_one() is False
        run(
            "UPDATE observation SET origin = 'live' WHERE event_id = %s",
            (found[0],),
        )
        assert run(asked, (found[1],)).scalar_one() is True
        assert run("SELECT usage_scanned(%s - 7)", (found[1],)).scalar_one() is False
        work.rollback()
    print("Verified five made-up centres that the application itself wrote.")
