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
    untouched, release, other_release, sender_of = (uuid4() for _ in range(4))
    # Two direct holds. A command of a device had the same number each time, but came from
    # another centre, or was no hold.
    elsewhere, reading = uuid4(), uuid4()
    direct = [elsewhere, reading]
    # Two people sent this one at once, so the command was refused, and the hold stood.
    refused = uuid4()
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("SET LOCAL session_replication_role = replica")
        run(
            "INSERT INTO principal VALUES (%s,%s,'upgrade',%s)",
            (OWNER[0], sender_of, str(sender_of)),
        )
        # The one who was covered read the meter, and somebody else sent it later.
        # The one who covered also sent a hold that names no reader at all.
        for key, sender in (
            (hold, sender_of), (sent, COVER.principal_id), (refused, sender_of), *((k, uuid4()) for k in direct),
        ):  # fmt: skip
            run(
                """INSERT INTO loop_hold (operator_id, site_id, entity_id, id, loop_id,
                       policy_version, actor_id, release_event_id)
                   VALUES (%s,%s,%s,%s,%s,'v1',%s,%s)""",
                (*OWNER, key, loop, sender, release if key == hold else uuid4()),
            )
        run(
            """INSERT INTO observation (operator_id,event_id,site_id,entity_id,actor_id,
                   event_type,schema_version,correlation_id,occurred_at,business_date,
                   site_timezone,payload)
               VALUES (%s,%s,%s,%s,%s,'loop.held',1,%s,now(),current_date,'UTC','{}')""",
            (OWNER[0], hold, *OWNER[1:], BLAIR, hold),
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
        # Two loops are released. Only the first one ever had a hold.
        for one in (loop, untouched):
            run(
                """INSERT INTO centre_loop (operator_id,site_id,entity_id,loop_id,version,
                       status,policy_id,released_at,release_until,confirmed_version,
                       confirmed_at,confirmed_until)
                   VALUES (%s,%s,%s,%s,1,'released',%s,now(),now()+interval '1 hour',1,
                           now(),now()+interval '1 hour')""",
                (*OWNER, one, uuid4()),
            )
        # The one who was covered had closed the first hold.
        for one, key, person in (
            (loop, release, AVERY), (untouched, other_release, BLAIR),
        ):  # fmt: skip
            run(
                """INSERT INTO release_evidence (operator_id,site_id,entity_id,id,loop_id,
                       version,policy_revision,proof_id,reason,decided_at,valid_until,
                       actor_id)
                   VALUES (%s,%s,%s,%s,%s,2,1,%s,'lab_check',clock_timestamp(),
                           now()+interval '1 hour',%s)""",
                (*OWNER, key, one, uuid4(), person),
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
            assert (
                conn.exec_driver_sql(
                    "SELECT recorded_by FROM loop_hold WHERE id = %s", (refused,)
                ).scalar_one()
                == COVER.principal_id
            )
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
            # Each release was judged by the rules from before.
            released = """SELECT loop_id FROM centre_loop WHERE release_until > now()
                AND confirmed_until > now() AND loop_id = ANY (%s)"""
            assert conn.exec_driver_sql(
                released, ([loop, untouched],)
            ).scalars().all() == []  # fmt: skip
            # Nobody independent had decided about the first hold, so it is open again.
            assert conn.exec_driver_sql(
                "SELECT id FROM loop_hold WHERE release_event_id IS NULL"
                " AND loop_id = %s", (loop,)
            ).scalars().all() == [hold]  # fmt: skip
            # The rules hold for the owner again.
            forced = """SELECT bool_and(relforcerowsecurity) FROM pg_class WHERE oid IN (
                'loop_hold'::regclass, 'asset_reading'::regclass,
                'observation'::regclass,
                'sync_result'::regclass, 'writer_contact'::regclass,
                'centre_loop'::regclass, 'release_evidence'::regclass)"""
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
                ("observation", "event_id"), ("principal", "id"),
            ):  # fmt: skip
                conn.exec_driver_sql(
                    f"DELETE FROM {table} WHERE {column} = ANY (%s)",
                    ([hold, sent, refused, sender_of, *direct],),
                )
            conn.exec_driver_sql(
                "DELETE FROM release_evidence WHERE id = ANY (%s)",
                ([release, other_release],),
            )
            conn.exec_driver_sql(
                "DELETE FROM writer_contact WHERE loop_id = %s", (loop,)
            )
            conn.exec_driver_sql(
                "DELETE FROM centre_loop WHERE loop_id = ANY (%s)", ([loop, untouched],)
            )
    print("Verified that an upgrade keeps readers and ends earlier leases.")
