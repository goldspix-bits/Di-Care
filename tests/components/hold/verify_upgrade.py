"""An upgrade keeps who read a meter, and trusts no lease from before."""

from collections.abc import Callable
from uuid import uuid4

from sqlalchemy import Engine

from tools.ci.services.identity import AVERY, BLAIR, COVER, PRIMARY

OWNER = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)


def verify(admin: Engine, upgrade: Callable[[], None]) -> None:
    """`admin` is a database of revision 0048."""
    hold, device, loop = uuid4(), uuid4(), uuid4()
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("SET LOCAL session_replication_role = replica")
        # The one who was covered read the meter, and somebody else sent it later.
        run(
            """INSERT INTO loop_hold (operator_id, site_id, entity_id, id, loop_id,
                   policy_version, actor_id, release_event_id)
               VALUES (%s,%s,%s,%s,%s,'v1',%s,%s)""",
            (*OWNER, hold, loop, BLAIR, uuid4()),
        )
        run(
            """INSERT INTO sync_result (operator_id, site_id, entity_id, device_id,
                   sequence, event_id, recorded_by, occurred_at, body, body_hash,
                   actor_id, status, settled_at)
               VALUES (%s,%s,%s,%s,1,%s,%s,now(),'{}',%s,%s,'accepted',now())""",
            (*OWNER, device, hold, COVER.principal_id, "0" * 64, BLAIR),
        )
        run(
            """INSERT INTO writer_contact (operator_id, site_id, entity_id, loop_id,
                   device_id, sequence, pending, last_seen_at, lease_until)
               VALUES (%s,%s,%s,%s,%s,1,0,now(),now()+interval '1 hour')""",
            (*OWNER, loop, device),
        )
    upgrade()
    try:
        with admin.connect() as conn:
            row = conn.exec_driver_sql(
                "SELECT recorded_by, recorded_for FROM loop_hold WHERE id = %s", (hold,)
            ).one()
            assert row.recorded_by == COVER.principal_id
            assert AVERY in row.recorded_for, row
            open_leases = (
                "SELECT count(*) FROM writer_contact WHERE lease_until > now()"
            )
            assert conn.exec_driver_sql(open_leases).scalar_one() == 0
    finally:
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            for table, column in (
                ("loop_hold", "id"), ("sync_result", "event_id"),
            ):  # fmt: skip
                conn.exec_driver_sql(
                    f"DELETE FROM {table} WHERE {column} = %s", (hold,)
                )
            conn.exec_driver_sql(
                "DELETE FROM writer_contact WHERE loop_id = %s", (loop,)
            )
    print("Verified that an upgrade keeps readers and ends earlier leases.")
