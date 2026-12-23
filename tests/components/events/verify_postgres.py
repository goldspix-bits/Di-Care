"""Verify receipts and the outbox under real PostgreSQL grants and transactions."""

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime
from time import monotonic, sleep
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, event

from app.events.service import Command, CommandConflict, Receipt, read_receipt, submit
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import scoped_transaction
from tools.ci.services.identity import (
    COVER,
    EXPIRED,
    PRIMARY,
    SECOND,
    SITE_ONLY,
    denied,
)


class ContextOnly:
    def allows(self, binding: Binding, action: str) -> bool:
        return action == "context.select"


class SyntheticEventPolicy(FixedRoles):
    def allows(self, binding: Binding, action: str) -> bool:
        return super().allows(binding, action) or action in {
            "events.submit",
            "events.read",
        }


def verify(admin: Engine, runtime: Engine) -> None:
    bindings = tuple(
        Binding(subject=str(scope.principal_id), role="capture", scope=scope)
        for scope in (
            PRIMARY,
            COVER,
            SECOND,
            SITE_ONLY,
            replace(COVER, assignment_id=EXPIRED),
        )
    )
    primary, cover, other_operator, other_entity, expired = bindings
    access = Access(runtime, "demo", bindings, SyntheticEventPolicy())
    with admin.begin() as conn:
        conn.exec_driver_sql("""
            GRANT SELECT, INSERT ON public.command_receipt TO scope_reader;
            GRANT INSERT ON public.event_audit, public.event_outbox TO scope_reader;
        """)
        conn.exec_driver_sql(
            "UPDATE public.site SET timezone='Asia/Kolkata' WHERE operator_id=%s AND id=%s",
            (PRIMARY.operator_id, PRIMARY.site_id),
        )
        baseline: int = conn.exec_driver_sql(
            "SELECT count(*) FROM public.observation"
        ).scalar_one()
        assert baseline > 0
        assert (
            conn.exec_driver_sql("""
            SELECT count(*) FROM public.observation WHERE device_id IS NOT NULL
        """).scalar_one()
            == 0
        )

    def command(n: int) -> Command:
        return Command(
            command_key=UUID(int=1000 + n),
            event_id=UUID(int=2000 + n),
            correlation_id=UUID(int=3000 + n),
            device_id=UUID(int=4000),
            sequence=n,
            occurred_at=datetime(2026, 12, 20, 23, 45, tzinfo=UTC),
            event_type="observation.recorded",
            payload={"synthetic_value": 42},
            destination="observations",
        )

    def record(request: Command, binding: Binding = primary) -> Receipt:
        return submit(access, binding.subject, binding, request)

    def counts() -> tuple[int, int, int, int]:
        with admin.connect() as conn:
            return (
                conn.exec_driver_sql(
                    "SELECT count(*) FROM public.command_receipt"
                ).scalar_one(),
                conn.exec_driver_sql(
                    "SELECT count(*) FROM public.observation"
                ).scalar_one()
                - baseline,
                conn.exec_driver_sql(
                    "SELECT count(*) FROM public.event_outbox"
                ).scalar_one(),
                conn.exec_driver_sql(
                    "SELECT count(*) FROM public.event_audit"
                ).scalar_one(),
            )

    for n, table in enumerate(
        ("command_receipt", "observation", "event_outbox", "event_audit"), 1
    ):
        failed = False

        def inject(
            conn: Connection,
            cursor: Any,
            statement: str,
            parameters: Any,
            context: Any,
            executemany: bool,
        ) -> None:
            nonlocal failed
            if statement.lstrip().startswith(f"INSERT INTO public.{table}"):
                failed = True
                raise RuntimeError("Injected after database write")

        event.listen(runtime, "after_cursor_execute", inject)
        try:
            try:
                record(command(n))
            except RuntimeError as error:
                assert str(error) == "Injected after database write"
            else:
                raise AssertionError(f"Expected injected failure after {table}")
        finally:
            event.remove(runtime, "after_cursor_execute", inject)
        assert failed and counts() == (0, 0, 0, 0), table

    initial = command(1)
    receipt = record(initial)
    assert receipt.event_id == initial.event_id
    assert record(initial) == receipt
    assert (
        read_receipt(access, primary.subject, primary, initial.command_key) == receipt
    )
    assert set(vars(receipt)) == {"event_id", "accepted_at"}
    assert counts() == (1, 1, 1, 3)
    for binding in (cover, other_entity):
        with denied():
            record(initial, binding)
        with denied():
            read_receipt(access, binding.subject, binding, initial.command_key)
    for binding in (expired, other_operator):
        with denied():
            read_receipt(access, binding.subject, binding, initial.command_key)
    with denied():
        read_receipt(access, cover.subject, primary, initial.command_key)
    with denied():
        read_receipt(
            Access(runtime, "demo", bindings, ContextOnly()),
            primary.subject,
            primary,
            initial.command_key,
        )
    for request in (
        replace(initial, payload={"synthetic_value": 43}),
        replace(command(99), sequence=initial.sequence),
    ):
        with denied():
            record(request)
    assert counts() == (1, 1, 1, 11)
    with scoped_transaction(runtime, cover.scope) as conn:
        assert (
            conn.exec_driver_sql(
                "SELECT count(*) FROM public.command_receipt"
            ).scalar_one()
            == 0
        )
    with denied("42501"), scoped_transaction(runtime, primary.scope) as conn:
        conn.exec_driver_sql("SELECT * FROM public.event_audit")
    with admin.connect() as conn:
        assert conn.exec_driver_sql(
            """
            SELECT actor_id, site_id, entity_id, device_id, device_sequence, business_date
            FROM public.observation WHERE event_id=%s
        """,
            (initial.event_id,),
        ).one() == (
            PRIMARY.principal_id,
            PRIMARY.site_id,
            PRIMARY.entity_id,
            initial.device_id,
            initial.sequence,
            date(2026, 12, 21),
        )
        assert conn.exec_driver_sql(
            """
            SELECT decision FROM public.event_audit WHERE command_key=%s ORDER BY audit_id
        """,
            (initial.command_key,),
        ).scalars().all() == [
            "accepted",
            "replayed",
            "redacted",
            "denied",
            "denied",
            "denied",
            "denied",
            "denied",
            "denied",
            "denied",
        ]
    for table in ("observation", "command_receipt", "event_audit"):
        with denied("55000"), admin.begin() as conn:
            conn.exec_driver_sql(f"UPDATE public.{table} SET operator_id=operator_id")
        with denied("55000"), admin.begin() as conn:
            conn.exec_driver_sql(f"DELETE FROM public.{table}")

    def race(first: Command, second: Command, replay: bool) -> None:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending: list[Future[Receipt]] = []

            def during_write(conn: Connection, event_id: UUID) -> None:
                assert event_id == first.event_id
                # The writer owns the reservation and device index entries.
                pid: int = conn.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()
                contender = pool.submit(record, second)
                pending.append(contender)
                deadline = monotonic() + 10
                with admin.connect() as probe:
                    probe.execution_options(isolation_level="AUTOCOMMIT")
                    while not probe.exec_driver_sql(
                        """
                        SELECT EXISTS (SELECT FROM pg_stat_activity WHERE datname=current_database()
                            AND usename='scope_reader' AND %s=ANY(pg_blocking_pids(pid)))
                    """,
                        (pid,),
                    ).scalar_one():
                        if contender.done():
                            contender.result()
                            raise AssertionError(
                                "Contender completed before the writer committed"
                            )
                        assert monotonic() < deadline, "No capture lock wait"
                        sleep(0.02)

            winner = submit(access, primary.subject, primary, first, during_write)
            assert len(pending) == 1
            if replay:
                assert pending[0].result(timeout=10) == winner
            else:
                assert isinstance(pending[0].exception(timeout=10), CommandConflict)

    race(command(5), command(5), replay=True)
    race(command(6), replace(command(7), sequence=6), replay=False)
    assert counts() == (3, 3, 3, 15)
    assert record(initial, other_operator).event_id == initial.event_id
    assert counts() == (4, 4, 4, 16)
    print(
        "Verified scoped command replay, rollback at each write, audit and capture races."
    )
