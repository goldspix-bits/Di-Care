"""Prove what a later review of holds, writer contact and releases asked for."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from time import monotonic, sleep
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.centre.readings.contracts import ReadingRequest, ReleaseRequest
from app.centre.readings.service import read_loop, record_reading, release_loop
from app.centre.writer.contracts import (
    ContactRequest,
    ContactResult,
    DeviceCentre,
    HoldRequest,
)
from app.centre.writer.service import record_hold, renew_contact
from app.identity.access import Access, Binding, FixedRoles
from app.identity.proof import Evidence, issue_proof
from app.identity.scope import Scope, scoped_transaction
from app.sessions.lifecycle import Refused
from app.sync.contracts import DeviceRequest, RevokeRequest, SyncRequest
from app.sync.service import enrol_device, revoke_device, sync
from tools.ci.services.identity import (
    AVERY,
    COVER,
    PRIMARY,
    SITE_ONLY,
    denied,
)

LOOP, TDS, COUNTER, DEVICE, CASEY = (UUID(int=i) for i in range(49_001, 49_006))
READS, DECIDES, OTHER_TDS, NEXT_LOOP = (UUID(int=i) for i in range(49_010, 49_014))
SECRET = "ab" * 32
OWNER = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)
AT = " WHERE operator_id=%s AND site_id=%s AND entity_id=%s AND loop_id=%s"
WAITING = """SELECT count(*) FROM pg_stat_activity
    WHERE datname = current_database() AND wait_event_type = 'Lock'"""


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def until_waiting(admin: Engine) -> None:
    deadline = monotonic() + 10
    while monotonic() < deadline:
        with admin.connect() as conn:
            if conn.exec_driver_sql(WAITING).scalar_one():
                return
        sleep(0.02)
    raise AssertionError("The expected lock wait never happened")


def seed(admin: Engine) -> None:
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("GRANT SELECT ON public.sync_device TO scope_reader")
        run(
            "GRANT EXECUTE ON FUNCTION public.name_hold_reader(uuid, uuid)"
            " TO scope_reader"
        )
        for scope, loop, meter in (
            (PRIMARY, LOOP, TDS),
            (SITE_ONLY, LOOP, OTHER_TDS),
            (PRIMARY, NEXT_LOOP, UUID(int=49_020)),
        ):
            owner = (scope.operator_id, scope.site_id, scope.entity_id)
            run(
                """INSERT INTO centre_loop
                    (operator_id,site_id,entity_id,loop_id,version,status,policy_id,
                     released_at,release_until,confirmed_version,confirmed_at,confirmed_until)
                    VALUES (%s,%s,%s,%s,1,'released',%s,now(),now()+interval '1 hour',
                            1,now(),now()+interval '1 hour')""",
                (*owner, loop, uuid4()),
            )
            run(
                """INSERT INTO asset_meter (operator_id,site_id,entity_id,id,asset_id,
                       asset_kind,loop_id,kind,unit,revision,cumulative)
                   VALUES (%s,%s,%s,%s,%s,'loop',%s,'tds','ppm',1,false)""",
                (*owner, meter, loop, loop),
            )
        # A machine that stands alone belongs to no loop.
        run(
            """INSERT INTO asset_meter (operator_id,site_id,entity_id,id,asset_id,
                   asset_kind,loop_id,kind,unit,revision,cumulative)
               VALUES (%s,%s,%s,%s,%s,'machine',NULL,'machine_hours','h',1,true)""",
            (*OWNER, COUNTER, COUNTER),
        )
        run(
            """INSERT INTO loop_policy (operator_id,site_id,entity_id,id,loop_id,revision,
                   release_minutes) VALUES (%s,%s,%s,%s,%s,1,60)""",
            (*OWNER, uuid4(), LOOP),
        )
        run(
            """INSERT INTO loop_check (operator_id,site_id,entity_id,loop_id,revision,
                   kind,unit,maximum,max_age_minutes)
               VALUES (%s,%s,%s,%s,1,'tds','ppm',50,30)""",
            (*OWNER, LOOP),
        )
        run(
            "INSERT INTO principal VALUES (%s,%s,'demo',%s)",
            (OWNER[0], CASEY, str(CASEY)),
        )
        for grant, person, relation in (
            (READS, CASEY, "capture"),
            (DECIDES, AVERY, "release"),
        ):
            run(
                """INSERT INTO assignment (operator_id,id,principal_id,site_id,entity_id,
                       relation,model_version,starts_at,expires_at)
                   VALUES (%s,%s,%s,%s,%s,%s,'v1',now()-interval '1 hour',
                           now()+interval '1 day')""",
                (OWNER[0], grant, person, *OWNER[1:], relation),
            )


def verify(admin: Engine, runtime: Engine) -> None:
    seed(admin)

    def bound(scope: Scope, role: str) -> Binding:
        return Binding(subject=str(scope.principal_id), role=role, scope=scope)

    avery, helper = bound(PRIMARY, "capture"), bound(COVER, "capture")
    casey = bound(replace(PRIMARY, principal_id=CASEY, assignment_id=READS), "capture")
    decider = bound(replace(PRIMARY, assignment_id=DECIDES), "release")
    manager, site_only = bound(PRIMARY, "manager"), bound(SITE_ONLY, "capture")

    def access(by: Binding) -> tuple[Access, str, Binding]:
        return Access(runtime, "demo", (by,), FixedRoles()), by.subject, by

    def owner_sql(sql: str, *params: object) -> None:
        with admin.begin() as conn:
            conn.exec_driver_sql(sql, params)

    def read(
        value: str = "9",
        by: Binding = casey,
        meter: UUID = TDS,
        unit: str = "ppm",
        at: datetime | None = None,
        knows: bool = True,
    ) -> UUID:
        last = read_loop(*access(casey), LOOP).last_hold_id if knows else None
        return record_reading(
            *access(by), uuid4(),
            ReadingRequest(
                meter_id=meter, value=value, unit=unit,
                captured_at=at or datetime.now(UTC),
                known_holds=(last, uuid4()) if last else (),
            ),
        ).result.reading_id  # fmt: skip

    def hold(by: Binding = casey, loop: UUID = LOOP, **more: object) -> UUID:
        given = dict(
            device_id=DEVICE, observed_at=datetime.now(UTC), policy_version="lab-1",
            kind="tds", value="61", unit="ppm", limit="50",
        )  # fmt: skip
        request = HoldRequest.model_validate({**given, **more})
        return record_hold(*access(by), uuid4(), loop, request).result.hold_id

    def version() -> int:
        with admin.connect() as conn:
            found: int = conn.exec_driver_sql(
                "SELECT version FROM centre_loop" + AT, (*OWNER, LOOP)
            ).scalar_one()
        return found

    def proof() -> UUID:
        at = datetime.now(UTC)
        with scoped_transaction(runtime, decider.scope) as conn:
            return issue_proof(
                conn, decider.scope, "loop.release", f"loop/{LOOP}", Evidence("mfa", at)
            ).proof_id

    def release(*evidence: UUID, given: UUID | None = None) -> UUID:
        return release_loop(
            *access(decider), uuid4(), LOOP, version(),
            ReleaseRequest(
                released_at=datetime.now(UTC), policy_revision=1, readings=evidence,
                proof_id=given or proof(), reason="lab_check",
            ),
        ).result.receipt.event_id  # fmt: skip

    def pass_time(seconds: int = 180) -> None:
        """As if the last holds were opened that much earlier."""
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            conn.exec_driver_sql(
                "UPDATE loop_hold SET opened_at=opened_at-%s*interval '1 second'"
                + AT + " AND opened_at > now() - interval '3 minutes'",
                (seconds, *OWNER, LOOP),
            )  # fmt: skip

    def close_all() -> None:
        """Start again without a hold. No statement of the application can do this."""
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            conn.exec_driver_sql(
                "UPDATE loop_hold SET release_event_id=%s" + AT
                + " AND release_event_id IS NULL",
                (done, *OWNER, LOOP),
            )  # fmt: skip

    # A hold ends with a release of its own loop, not with any other event.
    first = hold()
    unrelated = read(meter=COUNTER, unit="h", value="500")
    close = "UPDATE loop_hold SET release_event_id=%s WHERE operator_id=%s AND id=%s"
    with denied("23514"), admin.begin() as conn:
        conn.exec_driver_sql(close, (unrelated, OWNER[0], first))
    # A reading from before it does not count, nor one that does not name it. The clock of a tablet says nothing about that. The hold that it knew does.
    early = read(at=datetime.now(UTC) - timedelta(minutes=1))
    refused("evidence_incomplete", lambda: release(early))
    ahead = read(knows=False, at=datetime.now(UTC) + timedelta(minutes=1))
    refused("evidence_incomplete", lambda: release(ahead))
    done = release(read())
    with admin.connect() as conn:
        assert (
            conn.exec_driver_sql(
                "SELECT release_event_id FROM loop_hold WHERE id=%s", (first,)
            ).scalar_one()
            == done
        )
    # Nor does the release of one loop close a hold on the next.
    with denied("23514"), admin.begin() as conn:
        conn.exec_driver_sql(close, (done, OWNER[0], hold(loop=NEXT_LOOP)))

    # Nor does an earlier release close a later hold, whoever writes that.
    newer = hold()
    with denied("23514"), admin.begin() as conn:
        conn.exec_driver_sql(close, (done, OWNER[0], newer))
    close_all()

    # Water from before a closed hold does not renew the release either.
    before = datetime.now(UTC) - timedelta(minutes=4)
    hold()
    pass_time()
    release(read())
    late = read(at=before)
    refused("evidence_incomplete", lambda: release(late))

    # Whoever was covered by the reporter cannot decide, nor who read the meter.
    hold(by=helper)
    refused("not_independent", lambda: release(read()))
    close_all()
    hold(recorded_by=str(AVERY))
    refused("not_independent", lambda: release(read()))
    close_all()

    # The cover ended before the time on the hold, but that clock was ahead.
    ended = uuid4()
    owner_sql(
        """INSERT INTO assignment (operator_id,id,principal_id,site_id,entity_id,
               relation,model_version,starts_at,expires_at,delegated_from)
           VALUES (%s,%s,%s,%s,%s,'capture','v1',now()-interval '3 days',
                   now()-interval '2 days',%s)""",
        OWNER[0], ended, CASEY, *OWNER[1:], PRIMARY.assignment_id,
    )  # fmt: skip
    hold(by=casey)
    refused("not_independent", lambda: release(read()))
    close_all()
    # The same for a reading.
    pass_time()
    touched = read()
    refused("not_independent", lambda: release(touched))

    def long_ago(cover: UUID) -> None:
        owner_sql("ALTER TABLE assignment DISABLE TRIGGER USER")
        owner_sql(
            """UPDATE assignment SET starts_at=starts_at-interval '40 days',
                   expires_at=expires_at-interval '40 days' WHERE id=%s""",
            cover,
        )
        owner_sql("ALTER TABLE assignment ENABLE TRIGGER USER")

    long_ago(ended)

    # Nor somebody whom the reader of the meter covered, whoever sends the hold.
    hold(recorded_by=str(COVER.principal_id))
    refused("not_independent", lambda: release(read()))
    close_all()

    # The answer to a hold was lost before the device learned to name its centre and
    # the reader. The same hold then arrives with both, also from somebody else.
    again, seen = uuid4(), datetime.now(UTC)
    old = dict(
        device_id=DEVICE, observed_at=seen, policy_version="lab-1", kind="tds",
        value="61", unit="ppm", limit="50",
    )  # fmt: skip
    more = dict(
        old, recorded_by=AVERY,
        centre=dict(operator_id=OWNER[0], site_id=OWNER[1], entity_id=OWNER[2]),
    )  # fmt: skip

    def same(by: Binding, given: dict[str, object]) -> bool:
        body = HoldRequest.model_validate(given)
        held = record_hold(*access(by), again, LOOP, body)
        assert held.result.hold_id == again
        return held.created

    assert same(casey, old)
    assert not same(casey, more) and not same(avery, more)
    with admin.connect() as conn:
        assert (
            conn.exec_driver_sql(
                "SELECT accepted_at FROM command_receipt WHERE event_id=%s", (again,)
            ).scalar_one()
            == record_hold(
                *access(casey), again, LOOP, HoldRequest.model_validate(more)
            ).result.receipt.accepted_at
        )
    # Another content under the same number is still refused.
    for wrong in ({"value": "62"}, {"device_id": uuid4()}, {"observed_at": before}):
        refused("command_conflict", lambda w=wrong: same(casey, {**more, **w}))  # type: ignore[misc]
    # Now it names its reader, who cannot release the loop. No other name replaces it.
    refused("not_independent", lambda: release(read()))
    assert not same(casey, dict(more, recorded_by=CASEY))
    refused("not_independent", lambda: release(read()))
    close_all()

    # A device names two readers. The hold still counts, and neither can release it.
    for inner, outer in ((CASEY, AVERY), (AVERY, CASEY), (CASEY, COVER.principal_id)):
        body = HoldRequest.model_validate(dict(old, recorded_by=inner))
        assert record_hold(*access(casey), uuid4(), LOOP, body, outer).created
        refused("not_independent", lambda: release(read()))
        close_all()
    # The other name can also come later, in the batch or in the hold itself.
    later: tuple[tuple[UUID, UUID | None], ...] = ((CASEY, AVERY), (AVERY, None))
    for within, around in later:
        again = uuid4()
        body = HoldRequest.model_validate(dict(old, recorded_by=CASEY))
        assert record_hold(*access(casey), again, LOOP, body).created
        for _ in range(2):
            body = HoldRequest.model_validate(dict(old, recorded_by=within))
            assert not record_hold(*access(casey), again, LOOP, body, around).created
        with admin.connect() as conn:
            kept = conn.exec_driver_sql(
                "SELECT recorded_by, recorded_for FROM loop_hold WHERE id=%s", (again,)
            ).one()
        assert kept.recorded_by == CASEY and kept.recorded_for.count(AVERY) == 1, kept
        refused("not_independent", lambda: release(read()))
        close_all()

    # One request can name both readers, at first or when it is sent again.
    both = HoldRequest.model_validate(
        dict(old, recorded_by=CASEY, also_recorded_by=AVERY)
    )
    for first_sent in (both, HoldRequest.model_validate(dict(old, recorded_by=CASEY))):
        again = uuid4()
        assert record_hold(*access(casey), again, LOOP, first_sent).created
        assert not record_hold(*access(casey), again, LOOP, both).created
        with admin.connect() as conn:
            kept = conn.exec_driver_sql(
                "SELECT recorded_by, recorded_for FROM loop_hold WHERE id=%s", (again,)
            ).one()
        assert kept.recorded_by == CASEY and kept.recorded_for.count(AVERY) == 1, kept
        refused("not_independent", lambda: release(read()))
        close_all()
    again = uuid4()
    assert record_hold(*access(casey), again, LOOP, both).created
    refused("not_independent", lambda: release(read()))
    close_all()

    # A device sends its hold once more, and only now names the other reader. Or the
    # server stopped after the first name, and the device sends another one.
    sender, again = uuid4(), uuid4()
    enrol_device(
        *access(manager), uuid4(), sender,
        DeviceRequest(
            occurred_at=datetime.now(UTC), key_ref="device/names",
            proof_hash=sha256(SECRET.encode()).hexdigest(),
        ),
    )  # fmt: skip
    for more_names in ({}, {"also_recorded_by": AVERY}) * 2:
        content = {**old, "device_id": sender, "recorded_by": CASEY, **more_names}
        sent = SyncRequest.model_validate(
            {
                "proof": SECRET,
                "events": [
                    {
                        "sequence": 1,
                        "event_id": again,
                        "recorded_by": CASEY,
                        "body": {"kind": "hold", "loop_id": LOOP, "request": content},
                    }
                ],
            }
        )
        (answer,) = sync(*access(casey), sender, sent).results
        assert answer.status == "accepted", answer
    refused("not_independent", lambda: release(read()))
    close_all()
    for sequence, inside in ((2, True), (3, False)):
        again = uuid4()

        def from_device(reader: UUID, sequence: int = sequence) -> SyncRequest:
            request = {**old, "device_id": sender}
            if inside:
                request["recorded_by"] = reader
            body = {"kind": "hold", "loop_id": LOOP, "request": request}
            event = dict(
                sequence=sequence, event_id=again, recorded_by=reader, body=body
            )
            return SyncRequest.model_validate({"proof": SECRET, "events": [event]})

        with patch("app.sync.service.record_hold", side_effect=RuntimeError):
            try:
                sync(*access(casey), sender, from_device(AVERY))
            except RuntimeError:
                pass
        for _ in range(2):
            (answer,) = sync(*access(casey), sender, from_device(CASEY)).results
            assert answer.status == "accepted", answer
        refused("not_independent", lambda: release(read()))
        close_all()

    # A hold that waited or was accepted before its device could name the centre.
    for sequence, stopped in ((4, True), (5, False)):
        again = uuid4()

        def upgraded(
            centre: object, sequence: int = sequence, again: UUID = again
        ) -> SyncRequest:
            request = {**old, "device_id": sender, "centre": centre}
            content = {"kind": "hold", "loop_id": LOOP, "request": request}
            event = dict(
                sequence=sequence, event_id=again, recorded_by=CASEY, body=content
            )
            if centre is not None:
                request["also_recorded_by"] = AVERY
            return SyncRequest.model_validate({"proof": SECRET, "events": [event]})

        with patch(
            "app.sync.service.record_hold",
            side_effect=RuntimeError if stopped else record_hold,
        ):
            try:
                sync(*access(casey), sender, upgraded(None))
            except RuntimeError:
                pass
        # Such an old body does not have the field at all.
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            conn.exec_driver_sql(
                "UPDATE sync_result SET body = body #- '{request,centre}'"
                " WHERE event_id=%s",
                (again,),
            )
            conn.exec_driver_sql(
                "UPDATE observation SET payload = payload - 'centre' WHERE event_id=%s",
                (again,),
            )
        abroad = {**more["centre"], "site_id": uuid4()}  # type: ignore[dict-item]
        (answer,) = sync(*access(casey), sender, upgraded(abroad)).results
        assert answer.status == "conflict", answer
        for _ in range(2):
            (answer,) = sync(*access(casey), sender, upgraded(more["centre"])).results
            assert answer.status == "accepted", answer
        refused("not_independent", lambda: release(read()))
        close_all()

    # Somebody was named only as covered by another. As the reader of the meter, they
    # also bring those whom they covered.
    again = uuid4()
    body = HoldRequest.model_validate(dict(old, recorded_by=CASEY))
    record_hold(*access(casey), again, LOOP, body)
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            "UPDATE loop_hold SET recorded_for=%s WHERE id=%s",
            ([COVER.principal_id], again),
        )
    for _ in range(2):
        record_hold(*access(casey), again, LOOP, body, COVER.principal_id)
    with admin.connect() as conn:
        names: list[UUID] = conn.exec_driver_sql(
            "SELECT recorded_for FROM loop_hold WHERE id=%s", (again,)
        ).scalar_one()
    assert AVERY in names and len(names) < 6, names
    refused("not_independent", lambda: release(read()))
    close_all()

    # The clock of the device was eight days ahead, and its cover had just ended.
    ended = uuid4()
    owner_sql(
        """INSERT INTO assignment (operator_id,id,principal_id,site_id,entity_id,
               relation,model_version,starts_at,expires_at,delegated_from)
           VALUES (%s,%s,%s,%s,%s,'capture','v1',now()-interval '3 hours',
                   now()-interval '1 minute',%s)""",
        OWNER[0], ended, CASEY, *OWNER[1:], PRIMARY.assignment_id,
    )  # fmt: skip
    hold(observed_at=datetime.now(UTC) + timedelta(days=8))
    refused("not_independent", lambda: release(read()))
    close_all()
    long_ago(ended)

    # A name that arrives after the release ends it, if that person had decided.
    for named, still in ((uuid4(), True), (AVERY, False)):
        again = uuid4()
        record_hold(*access(casey), again, LOOP, body)
        pass_time()
        release(read())
        record_hold(*access(casey), again, LOOP, body, named)
        with admin.connect() as conn:
            assert (
                conn.exec_driver_sql(
                    "SELECT release_until > now() FROM centre_loop" + AT,
                    (*OWNER, LOOP),
                ).scalar_one()
                is still
            )
    # That hold is open again, so the same person cannot simply decide once more.
    refused("not_independent", lambda: release(read()))
    close_all()

    # A reading of another centre is unknown here, whoever recorded it.
    elsewhere = read(by=site_only, meter=OTHER_TDS)
    refused("evidence_incomplete", lambda: release(elsewhere))

    # The second factor has to be fresh when the decision is made, not before a wait.
    evidence = read()
    with ThreadPoolExecutor(1) as pool:
        nearly_over = proof()
        owner_sql("ALTER TABLE step_up_proof DISABLE TRIGGER USER")
        owner_sql(
            "UPDATE step_up_proof SET expires_at=clock_timestamp()+interval '2 seconds'"
            " WHERE id=%s",
            nearly_over,
        )
        owner_sql("ALTER TABLE step_up_proof ENABLE TRIGGER USER")
        with admin.begin() as conn:
            conn.exec_driver_sql(
                "SELECT 1 FROM centre_loop" + AT + " FOR UPDATE", (*OWNER, LOOP)
            )
            slow = pool.submit(release, evidence, given=nearly_over)
            until_waiting(admin)
            sleep(2.5)
        refused("step_up_required", lambda: slow.result(10))

    # A hold goes only to the centre of its device.
    centre = DeviceCentre(operator_id=OWNER[0], site_id=OWNER[1], entity_id=None)
    refused("other_centre", lambda: hold(centre=centre))

    # Two readings of one counter outside any loop take turns.
    now = datetime.now(UTC)
    read("80", meter=COUNTER, unit="h", at=now - timedelta(minutes=9))
    with ThreadPoolExecutor(1) as pool:
        with scoped_transaction(runtime, casey.scope) as conn:
            event = _event(conn, casey.scope)
            conn.exec_driver_sql(
                """INSERT INTO asset_reading (operator_id,site_id,entity_id,id,meter_id,
                       value,unit,captured_at,actor_id)
                   VALUES (%s,%s,%s,%s,%s,100,'h',%s,%s)""",
                (*OWNER, event, COUNTER, now - timedelta(minutes=8), CASEY),
            )
            lower = pool.submit(
                read, "90", casey, COUNTER, "h", now - timedelta(minutes=7)
            )
            until_waiting(admin)
        reset = lower.result(10)
    with admin.connect() as conn:
        assert (
            conn.exec_driver_sql(
                "SELECT review FROM asset_reading WHERE id=%s", (reset,)
            ).scalar_one()
            == "counter_reset"
        )

    # Two later readings arrive in the other order. The counter was reset all the same.
    newest = read("190", meter=COUNTER, unit="h", at=now - timedelta(minutes=2))
    highest = read("200", meter=COUNTER, unit="h", at=now - timedelta(minutes=4))
    between = read("185", meter=COUNTER, unit="h", at=now - timedelta(minutes=3))
    with admin.connect() as conn:
        reviews: list[str | None] = [
            conn.exec_driver_sql(
                "SELECT review FROM asset_reading WHERE id=%s", (one,)
            ).scalar_one()
            for one in (newest, highest, between)
        ]
    assert reviews == [None, "counter_reset", None], reviews

    # Casey covered Avery when this was read, and sent it later as Casey alone.
    owner_sql(
        """INSERT INTO assignment (operator_id,id,principal_id,site_id,entity_id,
               relation,model_version,starts_at,expires_at,delegated_from)
           VALUES (%s,%s,%s,%s,%s,'capture','v1',now()-interval '20 minutes',
                   now()-interval '5 minutes',%s)""",
        OWNER[0], ended := uuid4(), CASEY, *OWNER[1:], PRIMARY.assignment_id,
    )  # fmt: skip
    pass_time()
    covered = read(at=datetime.now(UTC) - timedelta(minutes=10))
    refused("not_independent", lambda: release(covered))
    long_ago(ended)
    release(read())

    writer(admin, avery, manager, access)
    print("Verified the independence, age and origin of holds, contact and releases.")


def _event(conn: object, scope: Scope) -> UUID:
    event = uuid4()
    conn.exec_driver_sql(  # type: ignore[attr-defined]
        """INSERT INTO observation (operator_id,event_id,site_id,entity_id,actor_id,
               event_type,schema_version,correlation_id,occurred_at,business_date,
               site_timezone,payload)
           VALUES (%s,%s,%s,%s,%s,'reading.recorded',1,%s,now(),current_date,'UTC','{}')""",
        (scope.operator_id, event, scope.site_id, scope.entity_id,
         scope.principal_id, event),
    )  # fmt: skip
    return event


def writer(
    admin: Engine,
    nurse: Binding,
    manager: Binding,
    access: Callable[[Binding], tuple[Access, str, Binding]],
) -> None:
    """Only the designated device renews the lease, and only for what is recent."""

    def contact(
        sequence: int,
        echo: datetime | None = None,
        proof: str | None = SECRET,
        pending: int = 0,
    ) -> ContactResult:
        return renew_contact(
            *access(nurse), LOOP,
            ContactRequest(
                device_id=DEVICE, sequence=sequence, pending=pending,
                last_contact=echo, proof=proof,
            ),
        )  # fmt: skip

    def renewed(sequence: int) -> ContactResult:
        return contact(sequence + 1, contact(sequence).contact_at)

    with admin.begin() as conn:
        conn.exec_driver_sql(
            """INSERT INTO writer_contact (operator_id,site_id,entity_id,loop_id,device_id)
               VALUES (%s,%s,%s,%s,%s)""",
            (*OWNER, LOOP, DEVICE),
        )
    # Without a registered proof nobody can say that this is the device.
    refused("writer_not_proven", lambda: contact(1))
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE writer_contact SET proof_hash=%s" + AT,
            (sha256(SECRET.encode()).hexdigest(), *OWNER, LOOP),
        )
    for wrong in (None, "cd" * 32):
        refused("writer_not_proven", lambda p=wrong: contact(9, proof=p))  # type: ignore[misc]
    # Those attempts did not use up a number of the real device.
    asked = contact(1)
    assert asked.readiness == "unknown" and asked.contact_at is not None
    answer = contact(2, asked.contact_at)
    assert answer.readiness == "released"
    # The lease counts from the contact before, whenever this report arrives.
    assert answer.lease_until == asked.contact_at + timedelta(seconds=30)
    # A report that names another moment, or none, does not extend it.
    later = datetime.now(UTC) + timedelta(hours=1)
    for sequence, echo in ((3, asked.contact_at), (4, None), (5, later)):
        assert contact(sequence, echo).lease_until == answer.lease_until
    assert contact(6, pending=1).readiness == "unknown"
    assert contact(7).readiness == "unknown"
    assert renewed(8).readiness == "released"

    # A revoked tablet cannot keep its loop open.
    now = datetime.now(UTC)
    enrol_device(
        *access(manager), uuid4(), DEVICE,
        DeviceRequest(
            occurred_at=now, key_ref="vault/tablet-49", proof_hash="a" * 64
        ),
    )  # fmt: skip
    assert renewed(10).readiness == "released"
    revoke_device(
        *access(manager), uuid4(), DEVICE, RevokeRequest(occurred_at=now, reason="lost")
    )
    # Nothing starts or is released on what it reported before, not even for a second.
    with admin.connect() as conn:
        left = conn.exec_driver_sql(
            "SELECT lease_until, sequence FROM writer_contact" + AT, (*OWNER, LOOP)
        ).one()
    assert left.lease_until is None and left.sequence == 11, left
    refused("device_revoked", lambda: contact(12))
