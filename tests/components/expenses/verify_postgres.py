"""Approve one expense independently and export it once, under real grants."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError

from app.finance.expenses.contracts import (
    Expense,
    ExpenseDecisionRequest,
    ExpenseRequest,
    ExpenseReversalRequest,
)
from app.finance.expenses.erpnext import ErpNext, Settings
from app.finance.expenses.exporter import export_pending
from app.finance.expenses.policy import ExpensePolicy
from app.finance.expenses.service import (
    decide_expense,
    read_expenses,
    request_expense,
    request_reversal,
)
from app.identity.access import Access, Binding, FixedRoles
from app.identity.proof import Evidence, issue_proof
from app.identity.scope import Scope, scoped_transaction
from app.sessions.lifecycle import Refused
from tests.doubles.erpnext import Erp
from tests.doubles.receiver import Receiver
from tools.ci.services.identity import BLAIR, PRIMARY

DANA = UUID(int=130_050)
BOOKS = Settings(
    url="https://erp.example",
    company="Example Dialysis",
    currency="INR",
    decimals=2,
    expense_accounts={"maintenance": "Repairs - ED"},
    credit_account="Creditors - ED",
    cost_center="Main - ED",
    timezone="Asia/Kolkata",
)
POLICY = ExpensePolicy(limit_minor=500_000, currency="INR")
TABLES = (
    "expense", "expense_decision", "export_line", "export_ack", "stock_movement",
    "service_disposition", "comparison_case", "observation", "command_receipt",
)  # fmt: skip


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
        run("""
            GRANT SELECT, INSERT ON public.expense, public.export_ack TO scope_reader;
            GRANT SELECT ON public.expense_decision, public.export_line TO scope_reader;
            GRANT SELECT, INSERT, UPDATE (consumed_event)
                ON public.step_up_proof TO scope_reader;
            GRANT SELECT, INSERT, UPDATE (fence, lease_until, attempt, finished_at)
                ON public.job_lease TO scope_reader;
            GRANT EXECUTE ON FUNCTION
                public.decide_expense(uuid, uuid, text, uuid, text) TO scope_reader
        """)
        run(
            "INSERT INTO principal (operator_id,id,issuer,subject) VALUES (%s,%s,'demo',%s)",
            (owner[0], DANA, str(DANA)),
        )
        for n, (name, person, role) in enumerate(
            (
                ("clerk", PRIMARY.principal_id, "billing"),
                ("dana", DANA, "approver"),
                ("self", PRIMARY.principal_id, "approver"),
                ("delegate", BLAIR, "approver"),
            )
        ):
            grant = UUID(int=130_060 + n)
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
    clerk, dana = people["clerk"], people["dana"]
    access = Access(runtime, "demo", tuple(people.values()), FixedRoles())
    receiver = Receiver()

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

    def ask(
        source: str,
        amount: int = 125_000,
        currency: str = "INR",
        policy: ExpensePolicy | None = POLICY,
        key: UUID | None = None,
    ) -> UUID:
        body = ExpenseRequest(
            requested_at=now(), source_ref=source, category="maintenance",
            amount_minor=amount, currency=currency, evidence_ref="bill/7",
        )  # fmt: skip
        done = request_expense(
            access, clerk.subject, clerk, key or uuid4(), body, policy
        )
        return done.result.expense.expense_id

    def undo(target: UUID) -> UUID:
        body = ExpenseReversalRequest(
            requested_at=now(), reason="wrong_site", evidence_ref="bill/8"
        )
        done = request_reversal(access, clerk.subject, clerk, uuid4(), target, body)
        return done.result.expense.expense_id

    def proof(target: UUID, by: Binding) -> UUID:
        with scoped_transaction(runtime, by.scope) as conn:
            return issue_proof(
                conn, by.scope, "finance.expense.decide", f"expense/{target}",
                Evidence("mfa", now()),
            ).proof_id  # fmt: skip

    def decide(
        target: UUID,
        verdict: str = "approve",
        by: Binding = dana,
        given: UUID | None = None,
        at: datetime | None = None,
    ) -> Expense:
        body = ExpenseDecisionRequest.model_validate(
            dict(
                decided_at=at or now(), verdict=verdict, reason="checked",
                proof_id=given or proof(target, by),
            )
        )  # fmt: skip
        done = decide_expense(access, by.subject, by, uuid4(), target, body)
        return done.result.expense

    def export(most: int = 100) -> list[str]:
        with receiver.client() as client:
            found = export_pending(access, clerk.subject, clerk, client, most=most)
        return [status for _, status in found]

    def soon() -> None:
        """Let the leases of unfinished exports end."""
        with admin.begin() as conn:
            conn.exec_driver_sql(
                """UPDATE job_lease SET lease_until = now()
                   WHERE finished_at IS NULL"""
            )

    def shown(expense: UUID) -> tuple[str, str | None, str | None]:
        found = read_expenses(access, clerk.subject, clerk).expenses
        (row,) = [e for e in found if e.expense_id == expense]
        if row.export is None:
            return row.state, None, None
        return row.state, row.export.status, row.export.receiver_ref

    refused("policy_missing", lambda: ask("WO-0", policy=None))
    refused("currency_mismatch", lambda: ask("WO-0", currency="USD"))
    refused("over_limit", lambda: ask("WO-0", amount=500_001))
    before, key = counts(), uuid4()
    first = ask("WO-1", amount=500_000, key=key)
    assert first == key
    refused("duplicate_source", lambda: ask("WO-1"))
    grew(before, expense=1, observation=1, command_receipt=1)
    # A request alone sends nothing.
    assert export() == [] and shown(first) == ("open", None, None)

    refused("not_independent", lambda: decide(first, by=people["self"]))
    refused("not_independent", lambda: decide(first, by=people["delegate"]))
    refused("step_up_required", lambda: decide(first, given=uuid4()))
    refused("not_now", lambda: decide(first, at=now() - timedelta(days=1)))
    try:
        decide(first, by=clerk)
    except PermissionError:
        pass
    else:
        raise AssertionError("Expected denial")
    refused("not_reversible", lambda: undo(first))

    before = counts()

    def race(_: int) -> str:
        try:
            decide(first)
        except Refused as error:
            return error.code
        return "won"

    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(race, range(4))) == ["already_decided"] * 3 + ["won"]
    grew(before, expense_decision=1, export_line=1, observation=1, command_receipt=1)

    refused("duplicate_source", lambda: ask("WO-1"))

    # The receiver is slow. Then it accepts, but its answer is lost. The retry has
    # the same key, so it keeps one line.
    receiver.script = ["delay", "drop", "accept"]
    assert export() == ["delayed"] and shown(first)[1] == "delayed"
    refused("not_accepted", lambda: undo(first))
    # Another worker leaves it alone while the first one has the lease.
    assert export() == []
    soon()
    assert export() == ["unknown"] and shown(first)[1] == "delayed"
    refused("not_accepted", lambda: undo(first))
    soon()
    assert export() == ["accepted"]
    assert shown(first) == ("approved", "accepted", "LEDGER-1")
    soon()
    assert export() == [] and len(receiver.lines) == 1
    assert len({r["key"] for r in receiver.requests}) == 1 < len(receiver.requests)

    # One reversal, which names the original line.
    back = undo(first)
    refused("already_requested", lambda: undo(first))
    refused("not_independent", lambda: decide(back, by=people["self"]))
    assert decide(back).amount_minor == -500_000
    refused("not_reversible", lambda: undo(first))
    refused("not_reversible", lambda: undo(back))
    # Neither a failure nor an answer without a reference counts as accepted.
    receiver.script = ["fail", "nameless", "drop"]
    for _ in range(3):
        assert export() == ["unknown"] and shown(back)[1] == "pending"
        soon()
    assert export() == ["accepted"]
    original, reversal = receiver.lines.values()
    keys = list(receiver.lines)
    assert reversal["body"]["reverses"] == keys[0]
    assert original["body"]["amount_minor"] + reversal["body"]["amount_minor"] == 0
    assert shown(first)[1] == "reversed" and shown(back)[1] == "accepted"
    # The source was taken back, so the corrected bill can be entered again.
    ask("WO-1")

    # Rejected by the receiver is final, and nothing can be reversed.
    third = ask("WO-3")
    decide(third)
    receiver.script = ["reject"]
    assert export() == ["rejected"] and shown(third)[1] == "rejected"
    soon()
    assert export() == []
    refused("not_accepted", lambda: undo(third))

    # A line that keeps failing does not stop the ones behind it.
    stuck, behind = ask("WO-5"), ask("WO-6")
    decide(stuck)
    decide(behind)
    receiver.script = ["fail"]
    assert export(most=1) == ["unknown"]
    soon()
    assert export(most=1) == ["accepted"] and shown(behind)[1] == "accepted"
    soon()
    assert export(most=1) == ["accepted"] and shown(stuck)[1] == "accepted"

    # Several workers at once send one line once.
    crowd = ask("WO-7")
    decide(crowd)
    tries = len(receiver.requests)
    with ThreadPoolExecutor(4) as pool:
        sent = list(pool.map(lambda _: export(), range(4)))
    assert sorted(sent) == [[], [], [], ["accepted"]], sent
    assert len(receiver.requests) == tries + 1

    # The ledger refused this bill before, so it can be entered again.
    ask("WO-3")

    # Returned, corrected and rejected by the approver. Nothing is sent.
    fourth = ask("WO-4")
    assert decide(fourth, "return").state == "returned"
    better = ask("WO-4", amount=1)
    assert decide(better, "reject").state == "rejected"
    assert export() == []

    # The same job with the translator to ERPNext. The accountant there decides.
    erp = Erp()
    fifth = ask("WO-8", amount=123_450)
    decide(fifth)

    def post() -> list[str]:
        soon()
        transport = ErpNext(BOOKS, "key:secret", httpx.MockTransport(erp))
        with httpx.Client(base_url="http://ledger", transport=transport) as client:
            found = export_pending(access, clerk.subject, clerk, client)
        return [status for _, status in found]

    erp.lose = True
    assert post() == ["unknown"] and len(erp.entries) == 1
    erp.lose = False
    assert post() == ["delayed"] and shown(fifth)[1] == "delayed"
    refused("not_accepted", lambda: undo(fifth))
    # The job names the entry that it heard of, so a lost key makes no second one.
    lost = erp.entries[0]["di_care_key"]
    erp.entries[0]["di_care_key"] = None
    assert post() == ["delayed"] and len(erp.entries) == 1
    erp.entries[0] |= {"di_care_key": lost, "docstatus": 1}
    assert post() == ["accepted"]
    assert shown(fifth) == ("approved", "accepted", "ACC-JV-1")
    taken = undo(fifth)
    decide(taken)
    # The original is known by its name, whatever became of its key.
    erp.entries[0]["di_care_key"] = None
    assert post() == ["delayed"]
    erp.entries[1]["docstatus"] = 1
    assert post() == ["accepted"] and shown(fifth)[1] == "reversed"
    assert [one.get("reversal_of") for one in erp.entries] == [None, "ACC-JV-1"]
    # Independent of the service: every account of the books ends at zero.
    ends: dict[str, float] = {}
    for one in erp.entries:
        for side in one["accounts"]:
            ends[side["account"]] = (
                ends.get(side["account"], 0)
                + side["debit_in_account_currency"]
                - side["credit_in_account_currency"]
            )
    assert set(ends.values()) == {0} and len(ends) == 2
    assert post() == []

    # No expense ever moves stock, or changes a session or a bill.
    after = counts()
    for table in ("stock_movement", "service_disposition", "comparison_case"):
        assert after[table] == before[table]

    def direct(
        engine: Engine, statement: str, *states: str, by: Binding = clerk
    ) -> None:
        try:
            with engine.begin() as conn:
                scope = by.scope
                for name, value in (
                    ("operator_id", scope.operator_id),
                    ("site_id", scope.site_id),
                    ("entity_id", scope.entity_id),
                    ("principal_id", scope.principal_id),
                    ("assignment_id", scope.assignment_id),
                ):
                    conn.exec_driver_sql(
                        "SELECT set_config(%s,%s,true)", (f"care.{name}", str(value))
                    )
                conn.exec_driver_sql(statement)
        except DBAPIError as error:
            assert getattr(error.orig, "sqlstate", None) in states, error
            return
        raise AssertionError("Expected denial: " + statement)

    for statement in (
        "UPDATE expense SET state='approved'",
        "INSERT INTO export_line (id) VALUES (gen_random_uuid())",
        f"SELECT decide_expense('{uuid4()}','{better}','approve','{uuid4()}','x')",
    ):
        direct(runtime, statement, "42501")
    # The database asks for the second factor too, not only the service.
    direct(
        runtime,
        f"SELECT decide_expense('{uuid4()}','{better}','approve','{uuid4()}','x')",
        "DC016",
        by=dana,
    )
    # An accepted line never gets a second final answer.
    direct(
        runtime,
        f"""INSERT INTO export_ack (operator_id,site_id,entity_id,line_id,status,
                receiver_ref,actor_id)
            SELECT operator_id,site_id,entity_id,id,'rejected','X',
                '{PRIMARY.principal_id}' FROM export_line LIMIT 1""",
        "23505",
        "23514",
    )
    for statement in (
        "UPDATE expense SET amount_minor=1",
        "UPDATE export_line SET kind='expense'",
        "DELETE FROM export_ack",
        "DELETE FROM expense_decision",
    ):
        direct(admin, statement, "23514", "55000")
    print("Verified independent expenses and one export for each on PostgreSQL.")
