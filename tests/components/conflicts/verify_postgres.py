"""Replay competing uses of one dialyzer under real grants and locks."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import scoped_transaction
from app.patients.keys import PatientKeys
from app.sessions.contracts import (
    FinishRequest,
    SessionView,
    StartRequest,
    UndeliveredRequest,
)
from app.sessions.lifecycle import Refused
from app.sessions.service import (
    commit_roster,
    finish_session,
    read_roster,
    record_undelivered,
    start_session,
)
from app.stock.catalogue.service import Catalogue
from app.stock.conflicts.contracts import Dispute
from app.stock.conflicts.service import Claimed, read_disputes, submit_claim
from app.stock.issue.contracts import UseRequest
from app.stock.issue.ledger import LedgerStock
from app.stock.issue.service import read_serial, record_use
from tools.ci.services.identity import (
    COVER,
    PRIMARY,
    SECOND,
    SITE,
    SITE_ONLY,
    denied,
)

DAY = date(2026, 8, 3)
HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
LOOP, STATION, RECIPE = (UUID(int=80_000 + n) for n in (1, 2, 3))
DIALYZER, TUBING = (UUID(int=80_010 + n) for n in (0, 1))
LOTS = {DIALYZER: UUID(int=80_020), TUBING: UUID(int=80_021)}
BOOKINGS = {
    **{f"Q{n}": "QA" for n in range(1, 10)},
    "R1": "QB",
    "R2": "QB",
}
TABLES = (
    "serial_use", "actual_component", "stock_movement", "serial_claim", "dispute",
    "dispute_member", "observation", "command_receipt", "event_outbox",
)  # fmt: skip


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def seed(admin: Engine, runtime: Engine) -> None:
    owner = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        # Every use recorded before the upgrade has its accepted claim.
        assert (
            run("""
            SELECT count(*) FROM serial_use u FULL JOIN serial_claim c
              ON (c.operator_id, c.event_id, c.serial_id, c.session_id,
                  c.expected_version, c.decision)
                 = (u.operator_id, u.event_id, u.serial_id, u.session_id,
                    u.use_no - 1, 'accepted')
            WHERE u.id IS NULL OR c.event_id IS NULL""").scalar_one()
            == 0
        )
        run("""
            GRANT SELECT, INSERT ON public.serial_claim, public.dispute,
                public.dispute_member TO scope_reader
        """)
        run(
            """INSERT INTO centre_loop (operator_id,site_id,entity_id,loop_id,version,
               status,policy_id,released_at,release_until,confirmed_version,
               confirmed_at,confirmed_until)
               VALUES (%s,%s,%s,%s,1,'released',%s,now(),now()+interval '1 hour',
                       1,now(),now()+interval '1 hour')""",
            (*owner, LOOP, UUID(int=80_004)),
        )
        run(
            """INSERT INTO centre_station (operator_id,site_id,entity_id,station_id,loop_id)
               VALUES (%s,%s,%s,%s,%s)""",
            (*owner, STATION, LOOP),
        )
        if not run(
            """SELECT EXISTS (SELECT FROM assignment WHERE relation = 'warehouse'
               AND principal_id = %s AND expires_at > now())""",
            (PRIMARY.principal_id,),
        ).scalar_one():
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,'warehouse','v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (owner[0], UUID(int=80_990), PRIMARY.principal_id, *owner[1:]),
            )
    catalogue = Catalogue(runtime)
    for n, (item, lot) in enumerate(LOTS.items()):
        base = 80_100 + n * 10
        catalogue.add_item(PRIMARY, item, f"CLAIM-{n}", "each")
        catalogue.add_conversion(PRIMARY, UUID(int=base), item, 1, "each", "1")
        catalogue.receive(
            PRIMARY, UUID(int=base + 1), "supplier", f"CLAIM-GRN-{n}",
            UUID(int=base + 2), item, UUID(int=base), "50", lot, f"CLAIM-{n}",
            date(2099, 1, 1), UUID(int=base + 3),
        )  # fmt: skip
    catalogue.add_recipe(
        PRIMARY, RECIPE, "CLAIM-KIT", 1, [(UUID(int=80_200), TUBING, "1")]
    )
    for n in range(1, 9):
        catalogue.issue_label(
            PRIMARY, UUID(int=80_300 + n), f"claim-{n}", "OPERATOR",
            1 if n == 5 else 3, "WAREHOUSE", LOTS[DIALYZER], UUID(int=80_103),
        )  # fmt: skip


def verify(admin: Engine, runtime: Engine) -> None:
    seed(admin, runtime)
    primary, cover, abroad, site_only = (
        Binding(subject=str(s.principal_id), role="capture", scope=s)
        for s in (PRIMARY, COVER, SECOND, SITE_ONLY)
    )
    access = Access(
        runtime,
        "demo",
        (primary, cover, abroad, site_only),
        FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )
    who = (access, primary.subject, primary)

    def now() -> datetime:
        return datetime.now(UTC)

    def counts() -> dict[str, int]:
        with admin.connect() as conn:
            return {
                t: conn.exec_driver_sql(f"SELECT count(*) FROM {t}").scalar_one()
                for t in TABLES
            }

    def grew(before: dict[str, int], **expected: int) -> None:
        after = counts()
        actual = {t: after[t] - before[t] for t in TABLES if after[t] != before[t]}
        assert actual == expected, actual

    content = (
        HEADER
        + "".join(f"{b},{SITE},{DAY},AM,{p},HD,PAYER\n" for b, p in BOOKINGS.items())
    ).encode()
    commit_roster(*who, uuid4(), content, sha256(content).hexdigest(), DAY, now())
    drafts = {v.source_booking_id: v for v in read_roster(*who, DAY).sessions}

    def start(name: str) -> SessionView:
        return start_session(
            *who, uuid4(), drafts[name].session_id, 1,
            StartRequest(
                occurred_at=now(), station_id=STATION, loop_id=LOOP, loop_version=1,
                patient_confirmed=True,
            ),
        ).result.session  # fmt: skip

    def finish(session: SessionView) -> SessionView:
        return finish_session(
            *who, uuid4(), session.session_id, session.version,
            FinishRequest(occurred_at=now(), outcome="completed"), LedgerStock(),
        ).result.session  # fmt: skip

    def body(serial: str, version: int = 0, **changes: Any) -> UseRequest:
        line = dict(line_id=uuid4(), lot_id=LOTS[TUBING], quantity="1")
        return UseRequest.model_validate(
            {
                "occurred_at": now(),
                "serial": serial,
                "serial_version": version,
                "capture": "barcode",
                "kit": {"recipe_id": RECIPE, "components": [line]},
                **changes,
            }
        )

    def claim(
        session: SessionView,
        request: UseRequest,
        key: UUID | None = None,
        by: Binding = primary,
    ) -> Claimed:
        return submit_claim(
            access, by.subject, by, key or uuid4(), session.session_id, request
        )

    def contested(reason: str, done: Claimed) -> UUID:
        assert (done.result.decision, done.result.reason) == ("contested", reason)
        assert done.result.use is None and done.result.dispute_id is not None
        return done.result.dispute_id

    def dispute(id: UUID) -> Dispute:
        (found,) = [d for d in read_disputes(*who).disputes if d.dispute_id == id]
        return found

    evidence = dict(serial_claim=1, observation=1, command_receipt=1, event_outbox=1)
    used = dict(serial_use=1, actual_component=1, stock_movement=2)

    # A use that nobody contests is recorded like any other.
    q1 = start("Q1")
    before, key, request = counts(), uuid4(), body("claim-1")
    done = claim(q1, request, key)
    assert (done.result.decision, done.result.dispute_id) == ("accepted", None)
    assert done.result.use is not None and done.result.use.use_no == 1
    grew(before, **used, **evidence)
    assert claim(q1, request, key).result == done.result
    refused("command_conflict", lambda: claim(q1, body("claim-1"), key))
    grew(before, **used, **evidence)

    # The second device saw the same version. Both observations stay, the unit
    # stops, and no stock moves again.
    q1 = finish(q1)
    q2, late, second = start("Q2"), body("claim-1"), uuid4()
    before = counts()
    done = claim(q2, late, second)
    first_dispute = contested("serial_changed", done)
    grew(before, dispute=1, dispute_member=2, **evidence)
    again = claim(q2, late, second)
    assert (again.created, again.result) == (False, done.result)
    refused("command_conflict", lambda: claim(q2, body("claim-1"), second))
    grew(before, dispute=1, dispute_member=2, **evidence)
    unit = read_serial(*who, "CLAIM-1")
    assert (unit.state, unit.uses) == ("HELD", 1)
    # A third one joins the same review.
    q3 = start("Q3")
    before = counts()
    assert contested("serial_unavailable", claim(q3, body("claim-1"), by=cover)) == (
        first_dispute
    )
    grew(before, dispute_member=1, **evidence)
    shown = dispute(first_dispute)
    assert (shown.serial, shown.expected_version) == ("CLAIM-1", 0)
    assert [(m.session_id, m.decision, m.reason) for m in shown.claims] == [
        (q1.session_id, "accepted", None),
        (q2.session_id, "contested", "serial_changed"),
        (q3.session_id, "contested", "serial_unavailable"),
    ]
    assert shown.claims[1].claim_id == second
    # Nobody can take the unit at the chairside, and care can still end.
    before = counts()
    refused(
        "serial_unavailable",
        lambda: record_use(
            *who, uuid4(), q3.session_id, q3.version, body("claim-1", unit.version)
        ),
    )
    grew(before)
    # The person takes another unit instead.
    record_use(*who, uuid4(), q3.session_id, q3.version, body("claim-2"))
    grew(
        before, serial_claim=1, observation=1, command_receipt=1, event_outbox=1, **used
    )
    finish(q2)

    # Two uses for one session. The unit of the second one stops as well.
    before = counts()
    double = contested("use_already_recorded", claim(q3, body("claim-3")))
    grew(before, dispute=1, dispute_member=2, **evidence)
    assert read_serial(*who, "CLAIM-3").state == "HELD"
    assert {m.session_id for m in dispute(double).claims} == {q3.session_id}
    assert {m.decision for m in dispute(double).claims} == {"accepted", "contested"}

    # Two at once, in whichever order they arrive.
    q4, q5 = start("Q4"), start("Q5")
    before = counts()
    with ThreadPoolExecutor(2) as pool:
        both = [
            pool.submit(claim, session, body("claim-4"), None, by)
            for session, by in ((q4, primary), (q5, cover))
        ]
    results = [b.result(10).result for b in both]
    assert sorted(r.decision for r in results) == ["accepted", "contested"]
    grew(
        before, dispute=1, dispute_member=2, serial_claim=2, observation=2,
        command_receipt=2, event_outbox=2, **used,
    )  # fmt: skip
    # Then two that both lose, against a unit that nobody holds yet.
    r1 = start("R1")
    q6 = start("Q6")
    before = counts()
    with ThreadPoolExecutor(2) as pool:
        both = [
            pool.submit(claim, q, body("claim-2"), None, by)
            for q, by in ((r1, primary), (q6, cover))
        ]
    ids = {b.result(10).result.dispute_id for b in both}
    assert len(ids) == 1 and None not in ids
    grew(
        before, dispute=1, dispute_member=3, serial_claim=2, observation=2,
        command_receipt=2, event_outbox=2,
    )  # fmt: skip
    reasons = {m.reason for m in dispute(ids.pop()).claims if m.decision == "contested"}  # type: ignore[arg-type]
    assert "wrong_patient" in reasons

    # A used-up unit stops for review too.
    claim(q6, body("claim-5"))
    assert read_serial(*who, "CLAIM-5").state == "EXHAUSTED"
    contested("uses_exhausted", claim(start("Q8"), body("claim-5", 1)))
    assert read_serial(*who, "CLAIM-5").state == "HELD"
    # Used on a device although the session was cancelled meanwhile.
    record_undelivered(
        *who, uuid4(), drafts["R2"].booking_id, 1,
        UndeliveredRequest(occurred_at=now(), outcome="cancelled", reason="patient_unwell"),
        LedgerStock(),
    )  # fmt: skip
    gone = contested("session_not_delivered", claim(drafts["R2"], body("claim-6")))
    assert [m.decision for m in dispute(gone).claims] == ["contested"]
    assert read_serial(*who, "CLAIM-6").state == "HELD"

    # What cannot be true is refused and leaves nothing.
    before = counts()
    q7 = drafts["Q7"]
    ahead = now() + timedelta(hours=2)
    refused("session_not_started", lambda: claim(q7, body("claim-7")))
    refused("unknown_serial", lambda: claim(r1, body("claim-404")))
    refused("time_in_future", lambda: claim(r1, body("claim-7", occurred_at=ahead)))
    refused("time_in_future", lambda: claim(q3, body("claim-7", occurred_at=ahead)))
    refused("unknown_serial", lambda: claim(q3, body("claim-404")))
    refused("not_found", lambda: claim(r1, body("claim-7"), by=abroad))
    refused("not_found", lambda: claim(r1, body("claim-7"), by=site_only))
    grew(before)
    assert read_serial(*who, "CLAIM-7").version == 0
    for other in (abroad, site_only):
        assert read_disputes(access, other.subject, other).disputes == ()

    # The database keeps the rules without the service.
    for table in ("serial_claim", "dispute", "dispute_member"):
        for sql in (f"UPDATE {table} SET actor_id = actor_id", f"DELETE FROM {table}"):
            with denied("42501"), scoped_transaction(runtime, PRIMARY) as conn:
                conn.exec_driver_sql(sql)
            with denied("55000"), admin.begin() as conn:
                conn.exec_driver_sql(sql)
    columns = "operator_id,site_id,entity_id,serial_id,session_id,patient_ref"
    forged = f"""INSERT INTO serial_claim ({columns},expected_version,event_id,decision,
        reason,actor_id) SELECT {columns},7,%s,%s,%s,actor_id FROM serial_claim
        WHERE event_id = %s"""
    with admin.connect() as conn:
        spare: UUID = conn.exec_driver_sql(
            """SELECT event_id FROM observation o WHERE event_type = 'session.started'
               AND operator_id = %s AND entity_id = %s LIMIT 1""",
            (PRIMARY.operator_id, PRIMARY.entity_id),
        ).scalar_one()
    # An accepted claim needs its accepted use.
    with denied("23514"), scoped_transaction(runtime, PRIMARY) as conn:
        conn.exec_driver_sql(forged, (spare, "accepted", None, second))
    # The unit of a dispute never returns by itself.
    with denied("55000"), scoped_transaction(runtime, PRIMARY) as conn:
        conn.exec_driver_sql(
            "UPDATE serial_unit SET state='AVAILABLE', version=version+1"
            " WHERE normalized_serial='CLAIM-1'"
        )
    with admin.connect() as conn:
        assert (
            conn.exec_driver_sql("""
            SELECT count(*) FROM dispute d JOIN serial_unit s
              ON (s.operator_id, s.site_id, s.entity_key, s.id)
                 = (d.operator_id, d.site_id, d.entity_key, d.serial_id)
            WHERE d.state = 'open' AND s.state <> 'HELD'""").scalar_one()
            == 0
        )
        # One dialyzer left stock for each unit, however often it was claimed.
        assert (
            conn.exec_driver_sql("""
            SELECT max(n) FROM (SELECT count(*) AS n FROM stock_movement
            WHERE kind = 'issue' GROUP BY serial_id) i""").scalar_one()
            == 1
        )
    print("Verified competing claims, one dispute and no second issue on PostgreSQL.")
