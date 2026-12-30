"""An upgrade keeps who read a meter, and trusts no lease from before."""

import os
from collections.abc import Callable
from uuid import uuid4

from sqlalchemy import Engine
from sqlalchemy.engine import make_url

from tools.ci.services.identity import (
    AVERY,
    BLAIR,
    COVER,
    PRIMARY,
    plain_owner,
)

OWNER = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)


def verify(
    admin: Engine, upgrade: Callable[[], None], downgrade: Callable[[], None]
) -> None:
    """`admin` is a database of revision 0048."""
    hold, sent, device, loop = uuid4(), uuid4(), uuid4(), uuid4()
    untouched = uuid4()
    # Three direct holds. A command of a device had the same number each time, but was
    # refused, came from another centre, or was no hold.
    refused, elsewhere, reading = (uuid4() for _ in range(3))
    direct = [refused, elsewhere, reading]
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("SET LOCAL session_replication_role = replica")
        # The one who was covered read the meter, and somebody else sent it later.
        # The one who covered also sent a hold that names no reader at all.
        for key, sender in (
            (hold, uuid4()), (sent, COVER.principal_id), *((k, uuid4()) for k in direct),
        ):  # fmt: skip
            run(
                """INSERT INTO loop_hold (operator_id, site_id, entity_id, id, loop_id,
                       policy_version, actor_id, release_event_id)
                   VALUES (%s,%s,%s,%s,%s,'v1',%s,%s)""",
                (*OWNER, key, loop, sender, uuid4()),
            )
        here, there = OWNER[1:], (uuid4(), None)
        for n, (place, key, kind, status) in enumerate(
            (
                (here, hold, "hold", "accepted"),
                (here, refused, "hold", "quarantined"),
                (there, elsewhere, "hold", "accepted"),
                (here, reading, "reading", "accepted"),
            ),
            1,
        ):
            run(
                """INSERT INTO sync_result (operator_id, site_id, entity_id, device_id,
                       sequence, event_id, recorded_by, occurred_at, body, body_hash,
                       actor_id, status, reason, settled_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,now(),jsonb_build_object('kind',%s::text,
                           'loop_id',%s::text),%s,%s,%s,%s,now())""",
                (
                    OWNER[0], *place, device, n, key, COVER.principal_id, kind, str(loop),
                    "0" * 64, BLAIR, status,
                    "command_conflict" if status == "quarantined" else None,
                ),
            )  # fmt: skip
        run(
            """INSERT INTO writer_contact (operator_id, site_id, entity_id, loop_id,
                   device_id, sequence, pending, last_seen_at, lease_until)
               VALUES (%s,%s,%s,%s,%s,1,0,now(),now()+interval '1 hour')""",
            (*OWNER, loop, device),
        )
        # Two loops are released, and only the first one ever had a hold.
        for one in (loop, untouched):
            run(
                """INSERT INTO centre_loop (operator_id,site_id,entity_id,loop_id,version,
                       status,policy_id,released_at,release_until,confirmed_version,
                       confirmed_at,confirmed_until)
                   VALUES (%s,%s,%s,%s,1,'released',%s,now(),now()+interval '1 hour',1,
                           now(),now()+interval '1 hour')""",
                (*OWNER, one, uuid4()),
            )
    # The owner of the tables can be an ordinary login, for which the rules hold too.
    before = os.environ["DATABASE_URL"]
    with plain_owner(admin) as owner:
        url = make_url(before).update_query_dict({"options": f"-c role={owner}"})
        os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
        try:
            upgrade()
        finally:
            os.environ["DATABASE_URL"] = before
    try:
        with admin.connect() as conn:
            row = conn.exec_driver_sql(
                "SELECT recorded_by, recorded_for FROM loop_hold WHERE id = %s", (hold,)
            ).one()
            assert row.recorded_by == COVER.principal_id
            assert AVERY in row.recorded_for, row
            covered = "SELECT %s = ANY (recorded_for) FROM loop_hold WHERE id = %s"
            assert conn.exec_driver_sql(covered, (AVERY, sent)).scalar_one()
            assert (
                conn.exec_driver_sql(
                    "SELECT count(recorded_by) FROM loop_hold WHERE id = ANY (%s)",
                    (direct,),
                ).scalar_one()
                == 0
            )
            open_leases = (
                "SELECT count(*) FROM writer_contact WHERE lease_until > now()"
            )
            assert conn.exec_driver_sql(open_leases).scalar_one() == 0
            # A release after a hold was judged by the rules from before.
            released = """SELECT loop_id FROM centre_loop WHERE release_until > now()
                AND confirmed_until > now() AND loop_id = ANY (%s)"""
            assert conn.exec_driver_sql(
                released, ([loop, untouched],)
            ).scalars().all() == [untouched]  # fmt: skip
            # The rules hold for the owner again.
            forced = """SELECT bool_and(relforcerowsecurity) FROM pg_class WHERE oid IN (
                'loop_hold'::regclass, 'asset_reading'::regclass,
                'observation'::regclass,
                'sync_result'::regclass, 'writer_contact'::regclass,
                'centre_loop'::regclass)"""
            assert conn.exec_driver_sql(forced).scalar_one()
        # A name that only this version keeps cannot be lost by going back.
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            conn.exec_driver_sql(
                "UPDATE loop_hold SET recorded_for = recorded_for || %s::uuid"
                " WHERE id = %s",
                (uuid4(), hold),
            )
        try:
            downgrade()
        except Exception as error:
            assert "Holds name more people" in str(error), error
        else:
            raise AssertionError("The downgrade forgot who read the meter")
    finally:
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            for table, column in (
                ("loop_hold", "id"), ("sync_result", "event_id"),
            ):  # fmt: skip
                conn.exec_driver_sql(
                    f"DELETE FROM {table} WHERE {column} = ANY (%s)",
                    ([hold, sent, *direct],),
                )
            conn.exec_driver_sql(
                "DELETE FROM writer_contact WHERE loop_id = %s", (loop,)
            )
            conn.exec_driver_sql(
                "DELETE FROM centre_loop WHERE loop_id = ANY (%s)", ([loop, untouched],)
            )
    print("Verified that an upgrade keeps readers and ends earlier leases.")
