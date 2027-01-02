"""What was fine when it was written down, and is not any more."""

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.audit.service import search
from app.identity.access import Access, Binding, FixedRoles
from app.identity.proof import Evidence, issue_proof
from app.identity.scope import Scope, scoped_transaction
from app.jobs import weekly
from app.patients.keys import PatientKeys
from app.sessions.downtime.contracts import PaperRequest
from app.sessions.downtime.service import enter_paper
from app.sessions.lifecycle import Refused
from app.sessions.service import commit_roster, read_roster
from app.stock.catalogue.service import Catalogue
from app.stock.issue.service import read_serial
from app.stock.reuse.contracts import ReleaseTest, ReuseDecision, ReusePolicyRequest
from app.stock.reuse.service import decide_policy, record_test, request_policy
from app.sync.contracts import DeviceRequest, SyncRequest
from app.sync.service import enrol_device, read_copy, sync
from tools.ci.services.identity import PRIMARY, SITE

HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"


def now() -> datetime:
    return datetime.now(UTC)


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def verify(admin: Engine, runtime: Engine) -> None:
    run, operator, entity = uuid4().hex[:6].upper(), PRIMARY.operator_id, uuid4()
    loop, station, device = uuid4(), uuid4(), uuid4()
    old_meter, new_meter = uuid4(), uuid4()

    def binding(person: UUID, role: str) -> Binding:
        scope = Scope(operator, person, SITE, entity, uuid4())
        return Binding(subject=str(person), role=role, scope=scope)

    nurse, keeper = binding(uuid4(), "capture"), binding(uuid4(), "warehouse")
    boss, doctor = binding(uuid4(), "manager"), binding(uuid4(), "medical")
    second, auditor = binding(uuid4(), "manager"), binding(uuid4(), "auditor")
    held = (nurse, keeper, boss, doctor, second, auditor)
    owner = (operator, SITE, entity)
    with admin.begin() as conn:
        sql = conn.exec_driver_sql
        sql("INSERT INTO billing_entity VALUES (%s,%s,%s)", (operator, entity, run))
        sql("INSERT INTO site_entity VALUES (%s,%s,%s)", owner)
        for one in held:
            person = one.scope.principal_id
            sql(
                "INSERT INTO principal VALUES (%s,%s,'demo',%s)",
                (operator, person, str(person)),
            )
            sql(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-%s*interval '1 day',now()+interval '1 day')""",
                (operator, one.scope.assignment_id, person, SITE, entity, one.role,
                 4 if one is second else 5),
            )  # fmt: skip
        sql(
            """INSERT INTO centre_loop (operator_id,site_id,entity_id,loop_id,version,
                   status) VALUES (%s,%s,%s,%s,1,'held')""",
            (*owner, loop),
        )
        sql(
            """INSERT INTO centre_station (operator_id,site_id,entity_id,station_id,loop_id)
               VALUES (%s,%s,%s,%s,%s)""",
            (*owner, station, loop),
        )
        # The loop got another meter, and its limit is in the unit of that one.
        meters = ((old_meter, "mg/L"), (new_meter, "ug/L"))
        for revision, (meter, unit) in enumerate(meters, 1):
            sql(
                """INSERT INTO asset_meter VALUES (%s,%s,%s,DEFAULT,%s,%s,'loop',%s,
                       'chlorine',%s,%s,false)""",
                (*owner, meter, loop, loop, unit, revision),
            )
        sql(
            """INSERT INTO loop_policy (operator_id,site_id,entity_id,id,loop_id,revision,
                   release_minutes) VALUES (%s,%s,%s,%s,%s,1,60)""",
            (*owner, uuid4(), loop),
        )
        sql(
            """INSERT INTO loop_check (operator_id,site_id,entity_id,loop_id,revision,kind,
                   unit,maximum,max_age_minutes)
               VALUES (%s,%s,%s,%s,1,'chlorine','ug/L',50,60)""",
            (*owner, loop),
        )
    access = Access(
        runtime, "demo", held, FixedRoles(), patients=PatientKeys(synthetic=True)
    )
    who = (access, nurse.subject, nurse)

    catalogue, lots, items = Catalogue(runtime), {}, {}
    for name in ("DZ", "TUBING"):
        items[name], lots[name] = uuid4(), (uuid4(), uuid4())
        conversion = uuid4()
        catalogue.add_item(keeper.scope, items[name], f"{run}-{name}", "each")
        catalogue.add_conversion(keeper.scope, conversion, items[name], 1, "each", "1")
        catalogue.receive(
            keeper.scope, uuid4(), "supplier", f"{run}-{name}", uuid4(), items[name],
            conversion, "10", lots[name][0], f"{run}-{name}", date(2099, 1, 1),
            lots[name][1],
        )  # fmt: skip
    recipe = uuid4()
    catalogue.add_recipe(
        keeper.scope, recipe, f"{run}-KIT", 1, [(uuid4(), items["TUBING"], "1")]
    )

    def allow(uses: int, volume: int) -> None:
        asked = ReusePolicyRequest(
            requested_at=now(), item_id=items["DZ"], max_uses=uses, min_volume_pct=volume,
            evidence_ref=f"IFU/{run}", reason="maker_permits",
        )  # fmt: skip
        made, _ = request_policy(access, boss.subject, boss, uuid4(), asked)
        target = made.policy.policy_id
        with scoped_transaction(runtime, doctor.scope) as conn:
            proof = issue_proof(
                conn, doctor.scope, "reuse.decide", f"reuse/{target}",
                Evidence("mfa", now()),
            )  # fmt: skip
        body = ReuseDecision(
            decided_at=now(), verdict="approve", reason="reviewed",
            proof_id=proof.proof_id,
        )  # fmt: skip
        decide_policy(access, doctor.subject, doctor, uuid4(), target, body)

    allow(5, 80)
    released, waiting, fresh = (f"{run}-{n}" for n in range(3))
    for serial in (released, waiting, fresh):
        catalogue.issue_label(
            keeper.scope, uuid4(), serial, "OPERATOR", 5, "WAREHOUSE", *lots["DZ"]
        )

    # Two treatments that are over, each with one of the first two dialyzers.
    begun = now() - timedelta(hours=6)
    day = begun.date()
    content = (
        HEADER
        + "".join(
            f"{run}-{n},{SITE},{day},AM,P-{run}-{n % 2},HD,PAYER\n" for n in range(4)
        )
    ).encode()
    commit_roster(*who, uuid4(), content, sha256(content).hexdigest(), day, now())
    sessions = {
        one.source_booking_id: one.session_id
        for one in read_roster(*who, day).sessions
        if one.source_booking_id.startswith(run)
    }
    enrol_device(
        access, boss.subject, boss, uuid4(), device,
        DeviceRequest(
            occurred_at=now(), key_ref=f"safe/{run}",
            proof_hash=sha256(b"0" * 64).hexdigest(),
        ),
    )  # fmt: skip
    began = now()
    for n, serial in enumerate((released, waiting)):
        session, start = sessions[f"{run}-{n}"], begun + timedelta(minutes=n)
        sheet = PaperRequest(
            paper_ref=f"{run}-{n}", station_id=station,
            started_at=start - timedelta(hours=5 * n),
            ended_at=start - timedelta(hours=5 * n) + timedelta(hours=4),
            outcome="completed",
        )  # fmt: skip
        enter_paper(*who, uuid4(), session, sheet)
        line = dict(line_id=uuid4(), lot_id=lots["TUBING"][0], quantity="1")
        request: dict[str, Any] = dict(
            occurred_at=sheet.started_at + timedelta(minutes=5), serial=serial,
            serial_version=0, capture="barcode",
            kit={"recipe_id": recipe, "components": [line]},
        )  # fmt: skip
        event = dict(
            sequence=n + 1, event_id=uuid4(), recorded_by=nurse.scope.principal_id,
            body=dict(kind="use", session_id=session, request=request),
        )  # fmt: skip
        body = SyncRequest.model_validate({"events": [event], "proof": "0" * 64})
        (answer,) = sync(*who, device, body).results
        assert answer.status == "accepted", answer

    def tested(serial: str) -> str:
        request = ReleaseTest(
            tested_at=now(), volume_pct=85, leak_passed=True, disinfectant_clear=True,
            label_readable=True, evidence_ref=f"FORM/{run}",
        )  # fmt: skip
        return record_test(*who, uuid4(), serial, request)[0].serial.state

    def offered() -> set[str]:
        return {one.serial for one in read_copy(*who, device, "0" * 64).serials}

    assert tested(released) == "AVAILABLE"
    assert offered() == {released, fresh}
    # A test has to be better from now on, and two uses are the limit. That also counts
    # for older labels and tests.
    allow(2, 90)
    assert offered() == {fresh}
    with admin.begin() as conn:
        # The second one was used once more before that.
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            """INSERT INTO serial_use (operator_id, site_id, entity_id, session_id,
                   serial_id, use_no, patient_ref, capture, verification_kind,
                   verified_by, event_id, actor_id)
               SELECT u.operator_id, u.site_id, u.entity_id, %s, u.serial_id, 2,
                   u.patient_ref, u.capture, u.verification_kind, u.verified_by,
                   gen_random_uuid(), u.actor_id
               FROM serial_use u JOIN serial_unit s ON s.id = u.serial_id
               WHERE s.serial = %s""",
            (sessions[f"{run}-3"], waiting),
        )
    refused("reuse_not_approved", lambda: tested(waiting))
    assert read_serial(*who, waiting).detail == "UNTESTED"
    with admin.begin() as conn:
        # That use has no event, and a backup with it could not be restored.
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            "DELETE FROM serial_use WHERE session_id = %s", (sessions[f"{run}-3"],)
        )

    # A limit in another unit says nothing about a meter.
    copied = {m.meter_id: m for m in read_copy(*who, device, "0" * 64).meters}
    assert copied[old_meter].maximum is None
    assert copied[new_meter].maximum == "50", copied[new_meter]

    # A paper sheet records the start and the end at once, and still names its session.
    found = search(
        access, auditor.subject, auditor, since=began - timedelta(minutes=1),
        until=now() + timedelta(minutes=1), person=None, object_ref=None, patient=None,
        refused_only=False, before=None,
    ).rows  # fmt: skip
    papers = {
        e.object_ref for e in found if e.operation == "session.entered_from_paper"
    }
    assert papers == {str(sessions[f"{run}-{n}"]) for n in "01"}, papers

    # Cover that is over takes nobody's own access away.
    cover, lender = uuid4(), boss.scope
    with admin.begin() as conn:
        sql = conn.exec_driver_sql
        sql("SET LOCAL session_replication_role = replica")
        sql(
            """INSERT INTO assignment (operator_id, id, principal_id, site_id, entity_id,
                   relation, model_version, starts_at, expires_at, delegated_from)
               VALUES (%s,%s,%s,%s,%s,'manager','v1',now()-interval '1 hour',
                       now()+interval '1 day',%s)""",
            (operator, cover, nurse.scope.principal_id, SITE, entity,
             lender.assignment_id),
        )  # fmt: skip
        sql(
            """INSERT INTO cover_grant (operator_id, assignment_id, delegate_id,
                   starts_at, ends_at)
               VALUES (%s,%s,%s,now()-interval '1 hour',now()+interval '1 day')""",
            (operator, cover, nurse.scope.principal_id),
        )

    def own() -> list[UUID]:
        with admin.connect() as conn:
            rows = conn.exec_driver_sql(
                "SELECT assignment_id FROM account_assignments('demo', %s)",
                (nurse.subject,),
            )
            return list(rows.scalars())

    assert own() == []
    for table, column in (("cover_grant", "assignment_id"), ("assignment", "id")):
        target = cover if table == "cover_grant" else lender.assignment_id
        for ended in ("now()", "NULL"):
            with admin.begin() as conn:
                conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
                conn.exec_driver_sql(
                    f"UPDATE {table} SET revoked_at = {ended} WHERE {column} = %s",
                    (target,),
                )
            wanted = [] if ended == "NULL" else [nurse.scope.assignment_id]
            assert own() == wanted, (table, ended)

    # The first manager cannot make the report of the week, so another one does.
    asked: list[str] = []

    def monday(_: Access, account: str, place: Binding) -> UUID | None:
        if place.scope.entity_id != entity:
            return None
        asked.append(account)
        if account == boss.subject:
            raise PermissionError("Not allowed")
        return uuid4()

    with patch.object(weekly, "run_monday", monday):
        made, stuck = weekly.make_due(
            Access(admin, "demo", (boss, second), FixedRoles())
        )
    assert asked == [boss.subject, second.subject], asked
    assert made == 1 and stuck == 0, (made, stuck)
    print("Verified stricter reuse, limits in their own unit and access that is over.")
