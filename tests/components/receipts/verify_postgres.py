"""Keep the file of a bill sealed, and find bills that look alike, under real grants."""

import json
from base64 import b64encode
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError

from app.finance.expenses.contracts import ExpenseFacts, ExpenseRequest
from app.finance.expenses.policy import ExpensePolicy
from app.finance.expenses.service import request_expense
from app.finance.receipts.service import keep_file, read_details, read_file
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.patients.keys import PatientKeyError, PatientKeys
from app.sessions.lifecycle import Refused
from tools.ci.services.identity import BLAIR, PRIMARY

POLICY = ExpensePolicy(limit_minor=500_000, currency="INR")
PHOTO = b"\xff\xd8\xff\xe0 synthetic receipt 1"
KEYS = PatientKeys.model_validate_json(
    json.dumps(
        {
            "operators": {
                str(PRIMARY.operator_id): {
                    "current": "k1",
                    "keys": {"k1": b64encode(b"1" * 32).decode()},
                    "lookup": b64encode(b"2" * 32).decode(),
                }
            }
        }
    )
)


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def seed(admin: Engine) -> dict[str, Binding]:
    owner = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)
    people = {}
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("""GRANT SELECT, INSERT ON public.evidence_file, public.expense_detail,
                public.expense, public.export_ack TO scope_reader;
            GRANT SELECT ON public.expense_decision, public.export_line TO scope_reader""")
        for n, (name, person, role) in enumerate(
            (
                ("clerk", PRIMARY.principal_id, "billing"),
                ("approver", BLAIR, "approver"),
                ("nurse", BLAIR, "capture"),
            )
        ):
            grant = UUID(int=139_060 + n)
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (owner[0], grant, person, *owner[1:], role),
            )
            people[name] = Binding(
                subject=str(person), role=role,
                scope=Scope(owner[0], person, *owner[1:], grant),
            )  # fmt: skip
    return people


def verify(admin: Engine, runtime: Engine) -> None:
    people = seed(admin)
    clerk, approver = people["clerk"], people["approver"]
    access = Access(
        runtime, "demo", tuple(people.values()), FixedRoles(), patients=KEYS
    )
    with admin.connect() as conn:
        today: date = conn.exec_driver_sql("SELECT current_date").scalar_one()

    def now() -> datetime:
        return datetime.now(UTC)

    def keep(content: bytes, by: Binding = clerk) -> Any:
        return keep_file(access, by.subject, by, uuid4(), now(), content)

    def enter(source: str, amount: int = 90_000, **facts: Any) -> UUID:
        given = {"supplier": "Synthetic Service Co", "billed_on": today, **facts}
        body = ExpenseRequest(
            requested_at=now(), source_ref=source, category="maintenance",
            amount_minor=amount, currency="INR", evidence_ref=source,
            facts=ExpenseFacts(**given),
        )  # fmt: skip
        done = request_expense(access, clerk.subject, clerk, uuid4(), body, POLICY)
        return done.result.expense.expense_id

    # The photo is sealed at rest, and opens only for people who see the expense.
    key, at = uuid4(), now()
    first = keep_file(access, clerk.subject, clerk, key, at, PHOTO)
    again = keep_file(access, clerk.subject, clerk, key, at, PHOTO)
    assert (first.created, again.created) == (True, False)
    assert first.result == again.result
    refused(
        "command_conflict",
        lambda: keep_file(access, clerk.subject, clerk, key, at, PHOTO + b"!"),
    )
    photo = first.result.evidence
    assert (photo.media_type, photo.size, photo.seen_before) == (
        "image/jpeg", len(PHOTO), None,
    )  # fmt: skip
    with admin.connect() as conn:
        body: Any = conn.exec_driver_sql(
            "SELECT body FROM evidence_file WHERE id = %s", (photo.evidence_id,)
        ).scalar_one()
    assert b"synthetic receipt" not in bytes(body)
    assert read_file(access, approver.subject, approver, photo.evidence_id) == (
        "image/jpeg",
        PHOTO,
    )
    for call in (
        lambda: read_file(
            access, people["nurse"].subject, people["nurse"], photo.evidence_id
        ),
        lambda: keep(PHOTO, approver),
    ):
        try:
            call()
        except PermissionError:
            continue
        raise AssertionError("Expected a denial")
    refused("not_found", lambda: read_file(access, clerk.subject, clerk, uuid4()))
    refused("unknown_file_type", lambda: keep(b"<script>"))
    try:
        KEYS.open_file(PRIMARY.operator_id, uuid4(), bytes(body))
    except PatientKeyError:
        pass
    else:
        raise AssertionError("A moved file opened")
    copy = keep(PHOTO).result.evidence
    assert copy.seen_before == photo.evidence_id

    # Without a key for the operator, nothing at all is kept.
    def kept() -> list[int]:
        with admin.connect() as conn:
            return [
                conn.exec_driver_sql(f"SELECT count(*) FROM {name}").scalar_one()
                for name in ("evidence_file", "observation", "command_receipt",
                             "event_audit", "event_outbox", "expense_detail")
            ]  # fmt: skip

    before = kept()
    for ring in (
        PatientKeys(),
        PatientKeys(operators={uuid4(): KEYS.operators[PRIMARY.operator_id]}),
    ):
        bare = replace(access, patients=ring)
        try:
            keep_file(bare, clerk.subject, clerk, uuid4(), now(), PHOTO + b"bare")
        except PatientKeyError:
            continue
        raise AssertionError("A file was kept without a key")
    assert kept() == before

    # The bill, what stands on it, and others that look the same.
    one = enter("REC-1", evidence_id=photo.evidence_id, asset_ref="RO-2")
    two = enter(
        "REC-2", supplier="synthetic service co", billed_on=today - timedelta(3)
    )
    three = enter("REC-3", 50_000, supplier="Other", evidence_id=copy.evidence_id)
    enter("REC-4", 90_000, billed_on=today - timedelta(30))
    enter("REC-5", 91_000)
    found = {
        d.expense_id: d
        for d in read_details(access, approver.subject, approver).details
    }
    assert set(found[one].similar) == {two, three}
    assert set(found[two].similar) == {one}
    assert (found[one].asset_ref, found[one].evidence_type) == ("RO-2", "image/jpeg")
    assert sorted(len(d.similar) for d in found.values()) == [0, 0, 1, 1, 2]
    refused("unknown_evidence", lambda: enter("REC-6", evidence_id=uuid4()))
    refused("billed_in_future", lambda: enter("REC-6", billed_on=today + timedelta(9)))
    # A refusal leaves nothing behind.
    enter("REC-6", 92_000)

    for engine, statement in (
        (runtime, "UPDATE expense_detail SET supplier = 'x'"),
        (runtime, "DELETE FROM evidence_file"),
        (admin, "UPDATE evidence_file SET size = 1"),
        (admin, "DELETE FROM expense_detail"),
    ):
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql(statement)
        except DBAPIError:
            continue
        raise AssertionError(f"Expected a refusal: {statement}")
    print("Verified sealed receipts, and bills that look alike.")
