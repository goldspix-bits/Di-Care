"""One scanner fails, a depot replaces it, and nobody else learns of it."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.hardware import contracts as c
from app.hardware.service import Step, board, change, note_contact
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.lifecycle import Refused
from app.sync.service import list_devices
from tools.ci.services.identity import PRIMARY, SECOND, SITE, denied

GRANTS = """
    REVOKE ALL ON public.hardware, public.hardware_case FROM scope_reader;
    GRANT SELECT, INSERT, UPDATE (seen_at) ON public.device_contact TO scope_reader;
    GRANT EXECUTE ON FUNCTION public.change_hardware(uuid, text, uuid, jsonb),
        public.list_hardware(), public.list_hardware_cases() TO scope_reader
"""


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def verify(admin: Engine, runtime: Engine) -> None:
    run, operator = uuid4().hex[:6].upper(), PRIMARY.operator_id
    centre, other, depot = uuid4(), uuid4(), uuid4()
    keeper_id = uuid4()

    def binding(person: UUID, role: str, entity: UUID) -> Binding:
        scope = Scope(operator, person, SITE, entity, uuid4())
        return Binding(subject=str(person), role=role, scope=scope)

    nurse = binding(PRIMARY.principal_id, "capture", centre)
    keeper = binding(keeper_id, "warehouse", depot)
    boss = binding(keeper_id, "manager", centre)
    stranger = binding(PRIMARY.principal_id, "capture", other)
    held = (nurse, keeper, boss, stranger)
    with admin.begin() as conn:
        run_sql = conn.exec_driver_sql
        run_sql(GRANTS)
        run_sql(
            "INSERT INTO principal VALUES (%s,%s,'demo',%s)",
            (operator, keeper_id, str(keeper_id)),
        )
        for n, entity in enumerate((centre, other, depot)):
            run_sql(
                "INSERT INTO billing_entity VALUES (%s,%s,%s)",
                (operator, entity, f"hw-{run}-{n}"),
            )
            run_sql(
                "INSERT INTO site_entity VALUES (%s,%s,%s)", (operator, SITE, entity)
            )
        for one in held:
            run_sql(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (
                    operator, one.scope.assignment_id, one.scope.principal_id, SITE,
                    one.scope.entity_id, one.role,
                ),
            )  # fmt: skip
    access = Access(runtime, "demo", held, FixedRoles())

    def now() -> datetime:
        return datetime.now(UTC)

    def act(
        by: Binding, step: Step, model: Any, target: UUID | None = None,
        key: UUID | None = None, **facts: Any,
    ) -> UUID:  # fmt: skip
        request = model(**{"recorded_at": now(), **facts})
        result, _ = change(
            access, by.subject, by, key or uuid4(), step, request, request.recorded_at,
            target,
        )  # fmt: skip
        return result.receipt.event_id

    def seen(by: Binding) -> c.HardwareBoard:
        return board(access, by.subject, by)

    def add(by: Binding, tag: str, kind: str, state: str = "spare") -> None:
        act(by, "add", c.HardwareRequest, asset_tag=tag, kind=kind, state=state)

    def report(tag: str, by: Binding = nurse, **more: Any) -> UUID:
        facts: dict[str, Any] = (
            dict(asset_tag=tag, fault_at=now(), diagnosis="does_not_read") | more
        )
        return act(by, "report", c.HardwareFault, **facts)

    broken, spare, printer = f"SC-{run}-1", f"SC-{run}-2", f"PR-{run}"
    add(boss, broken.lower(), "scanner", "in_use")
    add(keeper, spare, "scanner")
    add(keeper, printer, "printer")
    refused("tag_taken", lambda: add(keeper, broken, "scanner"))
    with denied():
        add(nurse, "NEW", "scanner")

    refused("unknown_hardware", lambda: report(spare))
    refused("unknown_hardware", lambda: report(broken, by=stranger))
    refused("time_in_future", lambda: report(broken, fault_at=now() + timedelta(1)))
    case = report(broken)
    refused("step_not_possible", lambda: report(broken))
    (mine,), (theirs,) = seen(nurse).cases, seen(keeper).cases
    assert (mine.case_id, mine.here, mine.asset_tag) == (case, True, broken)
    assert (theirs.case_id, theirs.here, theirs.late) == (case, False, None)
    assert seen(stranger).cases == () and seen(stranger).hardware == ()

    def send(tag: str) -> UUID:
        return act(
            keeper, "send", c.ReplacementSent, case, asset_tag=tag, courier="Rider 7",
            eta=now() + timedelta(hours=5),
        )  # fmt: skip

    def tested(by: Binding = nurse, **done: Any) -> UUID:
        return act(by, "close", c.ReplacementTested, case, **done)

    refused("step_not_possible", lambda: tested(scanned=True))
    act(keeper, "acknowledge", c.AcknowledgeRequest, case)
    refused(
        "step_not_possible",
        lambda: act(keeper, "acknowledge", c.AcknowledgeRequest, case),
    )
    with denied():
        act(nurse, "acknowledge", c.AcknowledgeRequest, case)
    refused("no_such_spare", lambda: send(printer))
    refused("no_such_spare", lambda: send("NONE"))
    send(spare)
    refused("step_not_possible", lambda: send(spare))
    assert [h.asset_tag for h in seen(keeper).hardware] == [printer]
    assert {h.asset_tag: h.state for h in seen(nurse).hardware} == {
        broken: "faulty", spare: "on_way",
    }  # fmt: skip

    refused("unknown_hardware", lambda: tested(by=stranger, scanned=True))
    refused("test_missing", lambda: tested(printed=True))
    key, at = uuid4(), now()
    for _ in range(2):
        act(
            nurse, "close", c.ReplacementTested, case, key, recorded_at=at, scanned=True
        )
    act(boss, "settle", c.FaultySettled, case, outcome="quarantined")
    (done,) = seen(nurse).cases
    assert done.closed_at and done.settled == "quarantined"
    assert done.replacement_tag == spare and done.courier == "Rider 7"
    assert [(h.asset_tag, h.state) for h in seen(nurse).hardware] == [(spare, "in_use")]
    assert seen(keeper).cases == ()

    # No way around the functions, and none without a recorded command.
    from sqlalchemy import text

    from app.identity.scope import scoped_transaction

    for statement in (
        "SELECT * FROM public.hardware",
        "UPDATE public.hardware_case SET closed_at = now()",
        "SELECT public.change_hardware(gen_random_uuid(), 'add', NULL, '{}')",
    ):
        with denied("42501"), scoped_transaction(runtime, keeper.scope) as conn:
            conn.execute(text(statement))

    # A tablet that was silent for a day is named, until it asks for its lists again.
    device, enrolled = uuid4(), uuid4()
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            """INSERT INTO sync_device (operator_id, site_id, entity_id, device_id,
                   key_ref, enrolled_event_id, actor_id)
               VALUES (%s,%s,%s,%s,'browser',%s,%s)""",
            (operator, SITE, centre, device, enrolled, keeper_id),
        )
        conn.exec_driver_sql(
            """INSERT INTO observation (operator_id, event_id, site_id, entity_id, actor_id,
                   event_type, schema_version, correlation_id, occurred_at, received_at,
                   business_date, site_timezone, payload)
               SELECT operator_id, %s, site_id, entity_id, actor_id, 'device.enrolled',
                   1, %s, occurred_at, now() - interval '2 days', business_date,
                   site_timezone, '{}'
               FROM observation WHERE event_id = %s""",
            (enrolled, enrolled, key),
        )
    assert [s.device_id for s in seen(boss).silent] == [device]
    # A nurse's command enrolled it here, and the manager finds it all the same.
    listed = list_devices(access, boss.subject, boss).devices
    assert [d.device_id for d in listed] == [device]
    note_contact(access, nurse, device)
    note_contact(access, nurse, device)
    assert seen(boss).silent == ()
    outsider = Binding(
        subject=str(SECOND.principal_id), role="warehouse",
        scope=Scope(operator, SECOND.principal_id, SITE, depot, uuid4()),
    )  # fmt: skip
    with denied():
        seen(outsider)
    print("Verified one failed scanner, its replacement and a silent tablet.")
