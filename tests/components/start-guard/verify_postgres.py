"""Exercise both lock orders on a disposable database with synthetic identities."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from time import monotonic
from uuid import UUID

from sqlalchemy import Connection, Engine, text

from app.centre.guard.service import Start, StartDenied, start, terminate
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from tools.ci.services.identity import (
    OBSERVATION,
    OTHER,
    PRIMARY,
    SECOND,
    SITE_ONLY,
    denied,
)

STATION, LOOP, POLICY, EVENT = (UUID(int=i) for i in range(201, 205))
REQUEST = Start(STATION, LOOP, 3)


class ContextOnly:
    def allows(self, binding: Binding, action: str) -> bool:
        return action == "context.select"


class SyntheticCommands:
    def allows(self, binding: Binding, action: str) -> bool:
        return binding.role == "capture" and action in {
            "session.start",
            "session.terminate",
        }


def verify(admin: Engine, runtime: Engine) -> None:
    bindings = tuple(
        Binding(subject=str(s.principal_id), role="capture", scope=s)
        for s in (PRIMARY, SECOND, SITE_ONLY)
    )
    access = Access(runtime, "demo", bindings, SyntheticCommands())
    binding = bindings[0]
    subject = binding.subject
    key = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id, LOOP)
    target = " WHERE operator_id=%s AND site_id=%s AND entity_id=%s AND loop_id=%s"
    hold = "UPDATE centre_loop SET version=version+1, status='held'" + target

    with admin.begin() as conn:
        conn.exec_driver_sql("""
            GRANT SELECT, UPDATE (operator_id)
                ON public.centre_loop, public.centre_station TO scope_reader
        """)
        for scope in (PRIMARY, SECOND, SITE_ONLY, replace(SITE_ONLY, site_id=OTHER)):
            owner = (scope.operator_id, scope.site_id, scope.entity_id)
            conn.exec_driver_sql(
                """INSERT INTO centre_loop
                    (operator_id,site_id,entity_id,loop_id,version,status,policy_id,
                     released_at,release_until,confirmed_version,confirmed_at,confirmed_until)
                    VALUES (%s,%s,%s,%s,3,%s,%s,now(),now()+interval '1 hour',
                            3,now(),now()+interval '1 hour')""",
                (*owner, LOOP, "released" if scope == PRIMARY else "held", POLICY),
            )
            conn.exec_driver_sql(
                """INSERT INTO centre_station
                    (operator_id,site_id,entity_id,station_id,loop_id)
                    VALUES (%s,%s,%s,%s,%s)""",
                (*owner, STATION, LOOP),
            )

    def forbidden(conn: Connection, request: Start) -> None:
        raise AssertionError("An unsafe start reached the write")

    def record(conn: Connection) -> None:
        conn.exec_driver_sql(
            OBSERVATION,
            (*key[:1], EVENT, *key[1:3], PRIMARY.principal_id, EVENT),
        )

    for selected in bindings:
        with scoped_transaction(runtime, selected.scope) as conn:
            for table in ("centre_loop", "centre_station"):
                assert conn.execute(
                    text(f"SELECT operator_id,site_id,entity_id FROM {table}")
                ).all() == [
                    (
                        selected.scope.operator_id,
                        selected.scope.site_id,
                        selected.scope.entity_id,
                    )
                ]
        with denied("42501"), scoped_transaction(runtime, selected.scope) as conn:
            conn.exec_driver_sql("UPDATE centre_loop SET status='released'")
        with denied("42501"), scoped_transaction(runtime, selected.scope) as conn:
            conn.exec_driver_sql("UPDATE centre_station SET operator_id=operator_id")

    for other in bindings[1:]:
        with denied():
            start(access, other.subject, other, REQUEST, forbidden)
    for request in (
        Start(POLICY, LOOP, 3),
        Start(STATION, POLICY, 3),
        Start(STATION, LOOP, 2),
    ):
        with denied():
            start(access, subject, binding, request, forbidden)
    with denied():
        start(
            Access(runtime, "demo", bindings, ContextOnly()),
            subject,
            binding,
            REQUEST,
            forbidden,
        )
    with denied():
        terminate(access, bindings[1].subject, binding, record)
    with denied("23514"), admin.begin() as conn:
        conn.exec_driver_sql("UPDATE centre_loop SET status='held'" + target, key)

    # The write runs while both rows remain locked. NOWAIT proves this
    # without turning elapsed time into evidence of serialization.
    def write(conn: Connection, request: Start) -> int:
        for table in ("centre_station", "centre_loop"):
            with denied("55P03"), admin.begin() as probe:
                probe.exec_driver_sql(
                    "SELECT 1 FROM " + table + target + " FOR UPDATE NOWAIT", key
                )
        record(conn)
        return request.version

    assert start(access, subject, binding, REQUEST, write) == 3
    with admin.begin() as conn:
        assert (
            conn.exec_driver_sql(
                "SELECT count(*) FROM observation WHERE event_id=%s", (EVENT,)
            ).scalar_one()
            == 1
        )

    # A start that sees the old released snapshot must wait for a pending
    # hold, then reject the new row. Observe the wait before allowing commit.
    with ThreadPoolExecutor(max_workers=1) as pool:
        with admin.begin() as holder:
            assert holder.exec_driver_sql(hold, key).rowcount == 1
            future = pool.submit(start, access, subject, binding, REQUEST, forbidden)
            deadline = monotonic() + 10
            while not holder.scalar(
                text("""
                SELECT EXISTS (SELECT FROM pg_stat_activity
                    WHERE datname=current_database() AND usename='scope_reader'
                    AND pg_backend_pid() = ANY(pg_blocking_pids(pid)))
            """)
            ):
                assert not future.done() and monotonic() < deadline, "No hold lock wait"
        assert isinstance(future.exception(timeout=10), StartDenied)

    with denied():
        start(access, subject, binding, Start(STATION, LOOP, 4), forbidden)
    terminate(
        access,
        subject,
        binding,
        lambda conn: conn.exec_driver_sql(
            OBSERVATION,
            (
                PRIMARY.operator_id,
                LOOP,
                PRIMARY.site_id,
                PRIMARY.entity_id,
                PRIMARY.principal_id,
                LOOP,
            ),
        ),
    )
    with admin.connect() as conn:
        assert (
            conn.exec_driver_sql(
                "SELECT count(*) FROM observation WHERE event_id=%s", (LOOP,)
            ).scalar_one()
            == 1
        )
