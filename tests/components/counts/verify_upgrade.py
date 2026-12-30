"""An upgrade orders earlier counts by when they can have happened."""

import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import Engine
from sqlalchemy.engine import make_url

from tools.ci.services.identity import PRIMARY, plain_owner

OWNER = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)


def verify(
    admin: Engine, upgrade: Callable[[], None], downgrade: Callable[[], None]
) -> None:
    """`admin` is a database of revision 0049."""
    count, received = uuid4(), datetime.now(UTC)
    ahead = received + timedelta(minutes=4)

    def cutoff() -> datetime:
        with admin.connect() as conn:
            found: datetime = conn.exec_driver_sql(
                "SELECT cutoff FROM count_snapshot WHERE id = %s", (count,)
            ).scalar_one()
        return found

    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            """INSERT INTO observation (operator_id,event_id,site_id,entity_id,actor_id,
                   event_type,schema_version,correlation_id,occurred_at,received_at,
                   business_date,site_timezone,payload)
               VALUES (%s,%s,%s,%s,%s,'stock.counted',1,%s,%s,%s,%s,'UTC','{}')""",
            (OWNER[0], count, *OWNER[1:], PRIMARY.principal_id, count, ahead, received,
             received.date()),
        )  # fmt: skip
        conn.exec_driver_sql(
            """INSERT INTO count_snapshot (operator_id,site_id,entity_id,id,event_id,
                   cutoff,business_date,source_version,actor_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (*OWNER, count, count, ahead, received.date(), "0" * 64,
             PRIMARY.principal_id),
        )  # fmt: skip
    # The owner of the tables can be an ordinary login, for which the rules hold too.
    before = os.environ["DATABASE_URL"]
    with plain_owner(admin) as owner:
        url = make_url(before).update_query_dict({"options": f"-c role={owner}"})
        os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
        try:
            upgrade()
            # The clock that counted was ahead. A recount a minute later is newer.
            assert cutoff() == received
            with admin.connect() as conn:
                assert conn.exec_driver_sql(
                    """SELECT bool_and(relforcerowsecurity) FROM pg_class
                       WHERE oid IN ('count_snapshot'::regclass, 'observation'::regclass)"""
                ).scalar_one()
            downgrade()
            assert cutoff() == ahead
        finally:
            os.environ["DATABASE_URL"] = before
            with admin.begin() as conn:
                conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
                for table, column in (
                    ("count_snapshot", "id"), ("observation", "event_id"),
                ):  # fmt: skip
                    conn.exec_driver_sql(
                        f"DELETE FROM {table} WHERE {column} = %s", (count,)
                    )
    print("Verified that an upgrade orders earlier counts by their arrival.")
