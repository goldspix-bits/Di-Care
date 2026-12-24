"""Search the audit as an auditor, and as people who may not."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from app.audit.contracts import AuditPage
from app.audit.service import SHOWN, search
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope, scoped_transaction
from app.sessions.lifecycle import Refused
from tools.ci.services.identity import PRIMARY, SECOND, SITE_ONLY, denied

GRANT = """
    GRANT EXECUTE ON FUNCTION public.search_audit(timestamptz, timestamptz, uuid, text,
        uuid, boolean, timestamptz, text, bigint, integer) TO scope_reader
"""
READ = """
    INSERT INTO read_audit (operator_id, site_id, entity_id, actor_id, operation,
        object_ref, decision, recorded_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
"""


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def verify(admin: Engine, runtime: Engine) -> None:
    def auditor(scope: Scope, number: int) -> Binding:
        held = Scope(
            scope.operator_id, scope.principal_id, scope.site_id, scope.entity_id,
            UUID(int=number),
        )  # fmt: skip
        with admin.begin() as conn:
            conn.exec_driver_sql(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,'auditor','v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (
                    held.operator_id, held.assignment_id, held.principal_id,
                    held.site_id, held.entity_id,
                ),
            )  # fmt: skip
        return Binding(subject=str(scope.principal_id), role="auditor", scope=held)

    mine, abroad, next_door = (
        auditor(scope, 76_001 + n)
        for n, scope in enumerate((PRIMARY, SECOND, SITE_ONLY))
    )
    # The right role for the application, without the assignment behind it.
    pretender = mine.model_copy(update={"scope": PRIMARY})
    nurse = Binding(subject=mine.subject, role="capture", scope=PRIMARY)
    access = Access(
        runtime, "demo", (mine, abroad, next_door, pretender, nurse), FixedRoles()
    )

    def look(by: Binding = mine, **asked: Any) -> AuditPage:
        fields: dict[str, Any] = dict(
            since=None, until=None, person=None, object_ref=None, patient=None,
            refused_only=False, before=None,
        )  # fmt: skip
        return search(access, by.subject, by, **{**fields, **asked})

    # An unlucky migration: without the grant, nobody searches.
    with denied("42501"):
        look()
    with admin.begin() as conn:
        conn.exec_driver_sql(GRANT)

    # A year of its own, so that rows of other proofs do not matter.
    start = datetime(2001, 1, 1, tzinfo=UTC)
    period: dict[str, Any] = dict(since=start, until=start + timedelta(days=1))
    patient, other, stranger = uuid4(), uuid4(), uuid4()
    session, foreign = uuid4(), uuid4()
    person = PRIMARY.principal_id
    wrote = [
        (PRIMARY, person, "readSession", str(session), "allowed"),
        (PRIMARY, stranger, "readSession", str(foreign), "denied"),
        (PRIMARY, person, "readDigest", f"{uuid4()}/{session}", "allowed"),
        (PRIMARY, person, "listDigests", "", "allowed"),
        (SECOND, SECOND.principal_id, "readSession", str(session), "allowed"),
        (SITE_ONLY, person, "readSession", str(session), "allowed"),
    ]
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run(
            "INSERT INTO principal VALUES (%s,%s,'demo',%s)",
            (PRIMARY.operator_id, stranger, str(stranger)),
        )
        for n, (scope, who, operation, name, decision) in enumerate(wrote):
            at = start + timedelta(hours=1, seconds=n)
            place = (scope.operator_id, scope.site_id, scope.entity_id)
            run(READ, (*place, who, operation, name, decision, at))
        place = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)
        # Sessions of two patients, with the import that every session comes from.
        batch = uuid4()
        run(
            """INSERT INTO import_batch (operator_id, id, site_id, entity_id, actor_id,
                source, source_date, schema_version, checksum)
               VALUES (%s,%s,%s,%s,%s,'audit-demo',current_date,1,sha256('audit'))""",
            (place[0], batch, *place[1:], person),
        )
        for line, (number, whose) in enumerate(
            ((session, patient), (foreign, other)), 1
        ):
            run(
                "INSERT INTO import_row VALUES (%s,%s,%s,'{}')", (place[0], batch, line)
            )
            booking: UUID = run(
                """INSERT INTO external_booking (operator_id, site_id, entity_id, source,
                    source_booking_id, fingerprint)
                   VALUES (%s,%s,%s,'audit-demo',%s,repeat('0',64)) RETURNING booking_id""",
                (*place, str(number)),
            ).scalar_one()
            run(
                """INSERT INTO care_session (operator_id, site_id, entity_id, id,
                    booking_id, patient_ref, batch_id, line, actor_id)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (*place, number, booking, whose, batch, line, person),
            )
        # The same moment for many rows, to turn pages inside it.
        for n in range(SHOWN + 5):
            run(READ, (*place, person, "listKits", str(n), "allowed",
                       start + timedelta(days=10)))  # fmt: skip

    found = look(**period).rows
    assert [(r.operation, r.decision) for r in found] == [
        ("listDigests", "allowed"), ("readDigest", "allowed"),
        ("readSession", "denied"), ("readSession", "allowed"),
    ]  # fmt: skip
    assert {r.kind for r in found} == {"read"}
    assert [r.person for r in look(**period, refused_only=True).rows] == [stranger]
    assert [r.person for r in look(**period, person=stranger).rows] == [stranger]
    assert len(look(**period, object_ref=str(session)).rows) == 2
    assert len(look(**period, object_ref=str(session)[:8]).rows) == 0
    seen = look(**period, patient=patient).rows
    assert [r.operation for r in seen] == ["readDigest", "readSession"]
    assert look(**period, patient=uuid4()).rows == ()
    assert look(**period, patient=patient, object_ref=str(foreign)).rows == ()

    # Each place and operator sees its own rows only, even for the same patient.
    for by in (abroad, next_door):
        (only,) = look(by, **period).rows
        assert only.person == by.scope.principal_id
        assert look(by, **period, patient=patient).rows == ()

    # Pages neither skip nor repeat a row.
    later: dict[str, Any] = dict(
        since=start + timedelta(days=9), until=start + timedelta(days=11)
    )
    first = look(**later)
    assert (len(first.rows), first.next is None) == (SHOWN, False)
    second = look(**later, before=first.next)
    assert (len(second.rows), second.next) == (5, None)
    assert len({r.object_ref for r in (*first.rows, *second.rows)}) == SHOWN + 5

    # Commands of the other proofs or this seed: denied ones do not say what they were.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            """INSERT INTO event_audit (operator_id, site_id, entity_id, actor_id,
                command_key, action, decision, recorded_at)
               VALUES (%s,%s,%s,%s,%s,'submit','denied',%s),
                      (%s,%s,%s,%s,%s,'read','accepted',%s)""",
            (*place, person, uuid4(), start + timedelta(hours=2)) * 2,
        )
    (newest, *_) = look(**period).rows
    assert (newest.kind, newest.operation, newest.decision) == (
        "command", "unknown", "denied",
    )  # fmt: skip
    assert len(look(**period).rows) == 5

    refused("invalid_period", lambda: look(since=start))
    refused("invalid_period", lambda: look(since=start, until=start))
    refused("invalid_page", lambda: look(before="soon"))
    with denied():
        look(nurse)
    with denied("42501"):
        look(pretender)
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE assignment SET revoked_at = clock_timestamp() WHERE id = %s",
            (next_door.scope.assignment_id,),
        )
    with denied():
        look(next_door, **period)
    with denied("42501"), scoped_transaction(runtime, mine.scope) as conn:
        conn.execute(text("SELECT count(*) FROM public.read_audit"))
    print(
        "Verified the audit search by time, person, record and patient on PostgreSQL."
    )
