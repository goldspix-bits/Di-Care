"""Give and end access under real grants, with two people for every grant."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from app.identity.access import Access, Binding, FixedRoles, Selection
from app.identity.proof import Evidence, issue_proof
from app.identity.scope import scoped_transaction
from app.people.contracts import (
    AccessDecision,
    AccessEnd,
    AccessRequest,
    Grant,
    HeadOfficeRequest,
)
from app.people.first import NotPossible, name_first
from app.people.service import (
    DECIDE,
    Done,
    decide_access,
    end_access,
    read_people,
    request_access,
)
from app.sessions.lifecycle import Refused
from tools.ci.services.identity import PRIMARY, SECOND, denied

FUNCTIONS = """
    GRANT EXECUTE ON FUNCTION public.account_assignments(text, text),
        public.request_access(uuid, text, text, text, text, timestamptz, timestamptz, text),
        public.decide_access(uuid, uuid, text, uuid, text),
        public.end_access(uuid, uuid, text), public.list_access() TO scope_reader;
    GRANT SELECT, INSERT, UPDATE (consumed_event) ON public.step_up_proof TO scope_reader
"""


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def verify(admin: Engine, runtime: Engine) -> None:
    operator, site = PRIMARY.operator_id, PRIMARY.site_id
    place, next_door = uuid4(), uuid4()
    with admin.begin() as conn:
        for entity in (place, next_door):
            conn.exec_driver_sql(
                "INSERT INTO billing_entity VALUES (%s,%s,%s)",
                (operator, entity, str(entity)),
            )
            conn.exec_driver_sql(
                "INSERT INTO site_entity VALUES (%s,%s,%s)", (operator, site, entity)
            )
    run = uuid4().hex[:8]
    asha, bela, cato = (f"{name}-{run}" for name in ("asha", "bela", "cato"))

    # The first administrators come from the command line, together and once.
    def first(*accounts: str, days: int = 30, at: UUID = place) -> int:
        return name_first(admin, operator, site, at, "demo", list(accounts), days)

    for accounts, days in (((asha,), 30), ((asha, asha), 30), ((asha, bela), 367)):
        try:
            first(*accounts, days=days)
        except NotPossible:
            continue
        raise AssertionError("Expected a refusal")
    assert first(asha, bela) == 2
    assert first(f"dora-{run}", f"emil-{run}", at=next_door) == 2
    try:
        first(cato, f"finn-{run}")
    except NotPossible:
        pass
    else:
        raise AssertionError("The place had administrators")

    access = Access(runtime, "demo", (), FixedRoles(), from_database=True)
    # Without the grants, the server knows nobody.
    with denied("42501"):
        access.held(asha)
    with admin.begin() as conn:
        conn.exec_driver_sql(FUNCTIONS)
    (a,), (b,) = access.held(asha), access.held(bela)
    (d,) = access.held(f"dora-{run}")
    assert (a.role, a.scope.entity_id) == ("admin", place)
    assert access.held("nobody") == ()
    assert Access(runtime, "other", (), FixedRoles(), None, True).held(asha) == ()
    # An invented binding does not become real by being sent.
    with denied():
        access.read(asha, a.model_copy(update={"role": "capture"}), "session.read")

    def now() -> datetime:
        return datetime.now(UTC)

    def ask(
        account: str, role: Any = "capture", by: Binding = a, key: UUID | None = None,
        starts: float = 0, days: float = 90, name: str = "Synthetic person",
    ) -> UUID:  # fmt: skip
        since = now() + timedelta(days=starts)
        return request_access(
            access, by.subject, by, key or uuid4(),
            AccessRequest(
                requested_at=now(), account=account, person_name=name, role=role,
                starts_at=since, expires_at=since + timedelta(days=days),
                reason="new_nurse",
            ),
        ).result.id  # fmt: skip

    def proof(target: UUID, by: Binding, action: str = DECIDE) -> UUID:
        with scoped_transaction(runtime, by.scope) as conn:
            return issue_proof(
                conn, by.scope, action, f"access/{target}", Evidence("mfa", now())
            ).proof_id

    def decide(
        target: UUID, by: Binding = b, verdict: Literal["approve", "reject"] = "approve",
        given: UUID | None = None, key: UUID | None = None, at: datetime | None = None,
    ) -> Done:  # fmt: skip
        return decide_access(
            access, by.subject, by, key or uuid4(), target,
            AccessDecision(
                decided_at=at or now(), verdict=verdict, reason="checked",
                proof_id=given or proof(target, by),
            ),
        )  # fmt: skip

    def end(target: UUID, by: Binding = a, key: UUID | None = None) -> Done:
        return end_access(
            access, by.subject, by, key or uuid4(), target,
            AccessEnd(ended_at=now(), reason="left"),
        )  # fmt: skip

    def grant(account: str, by: Binding = a) -> Grant:
        found = read_people(access, by.subject, by).grants
        return next(g for g in found if g.account == account)

    def rows(table: str) -> int:
        with admin.connect() as conn:
            return int(
                conn.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar_one()
            )

    # The head office is asked for by itself, and needs the second person as well.
    hana = f"hana-{run}"
    above = request_access(
        access, asha, a, uuid4(),
        HeadOfficeRequest(
            requested_at=now(), account=hana, person_name="Synthetic head office",
            starts_at=now(), expires_at=now() + timedelta(days=30), reason="compares",
        ),
    ).result.id  # fmt: skip
    refused("not_independent", lambda: decide(above, by=a))
    assert access.held(hana) == ()
    decide(above)
    (compares,) = access.held(hana)
    assert (compares.role, grant(hana).role) == ("headoffice", "headoffice")

    # Asking gives nothing. A second person approves, with a fresh second factor.
    wanted = ask(cato)
    (seen,) = read_people(access, asha, a).requests
    assert (seen.request_id, seen.account, seen.requested_by) == (
        wanted, cato, a.scope.principal_id,
    )  # fmt: skip
    assert access.held(cato) == ()
    tables = ("assignment", "principal", "access_decision", "observation")
    before = [rows(table) for table in tables]
    refused("not_independent", lambda: decide(wanted, by=a))
    refused("step_up_required", lambda: decide(wanted, given=uuid4()))
    refused("step_up_required", lambda: decide(wanted, given=proof(uuid4(), b)))
    refused("step_up_required", lambda: decide(wanted, given=proof(wanted, a)))
    refused(
        "step_up_required",
        lambda: decide(wanted, given=proof(wanted, b, "loop.release")),
    )
    refused("not_found", lambda: decide(uuid4()))
    # An administrator of the entity next door sees and decides nothing here.
    refused("not_found", lambda: decide(wanted, by=d))
    refused("not_found", lambda: end(b.scope.assignment_id, by=d))
    assert not read_people(access, d.subject, d).requests
    assert [rows(table) for table in tables] == before

    # Two answers at once count once, and a lost answer can be asked for again.
    def race(verdict: Literal["approve", "reject"]) -> str:
        try:
            decide(wanted, verdict=verdict)
        except Refused as error:
            return error.code
        return "won"

    given, key, at = proof(wanted, b), uuid4(), now()
    done = decide(wanted, given=given, key=key, at=at)
    again = decide(wanted, given=given, key=key, at=at)
    assert (done.created, again.created, again.result) == (True, False, done.result)
    with ThreadPoolExecutor(2) as pool:
        assert set(pool.map(race, ("approve", "reject"))) == {"already_decided"}
    raced = ask(f"race-{run}")

    def decide_raced(verdict: Literal["approve", "reject"]) -> str:
        try:
            decide(raced, verdict=verdict)
        except Refused as error:
            return error.code
        return "won"

    with ThreadPoolExecutor(2) as pool:
        ends = sorted(pool.map(decide_raced, ("approve", "reject")))
    assert ends == ["already_decided", "won"]

    # The new person works at this place only, in this role only.
    (c,) = access.held(cato)
    assert (c.role, c.scope.assignment_id) == ("capture", wanted)
    assert access.contexts(cato) == [
        Selection(operator_id=operator, site_id=site, entity_id=place)
    ]
    access.read(cato, c, "session.read")
    for action in ("access.read", "finance.review.read"):
        with denied():
            access.read(cato, c, action)
    with denied():
        read_people(access, cato, c)
    with scoped_transaction(runtime, c.scope) as conn:
        with denied("42501"):
            conn.execute(text("SELECT * FROM public.list_access()"))
    held = grant(cato)
    assert (held.state, held.requested_by, held.approved_by, held.person_name) == (
        "active", a.scope.principal_id, b.scope.principal_id, "Synthetic person",
    )  # fmt: skip
    # Nobody gets access for a time before the approval.
    assert held.starts_at > seen.starts_at

    # One role at a time at one place. The next one may follow without a gap.
    second = ask(cato, "manager")
    refused("has_role_here", lambda: decide(second))
    later = ask(cato, "manager", starts=90.01)
    decide(later)
    assert [g.state for g in read_people(access, asha, a).grants if g.account == cato] == [
        "planned", "active",
    ]  # fmt: skip
    assert [x.scope.assignment_id for x in access.held(cato)] == [wanted]

    # An administrator may ask for their own renewal, and never grants it.
    own = ask(bela, "admin", by=b, starts=30.01)
    refused("not_independent", lambda: decide(own, by=b))
    gift = ask(bela, "admin", by=a, starts=30.01)
    refused("not_independent", lambda: decide(gift, by=b))
    decide(own, by=a)

    # Too long, too far ahead or over already.
    refused("invalid_period", lambda: ask(f"x-{run}", starts=93))
    refused("invalid_period", lambda: ask(f"x-{run}", starts=-3, days=2))

    # Ending works at once, and nobody can end their own access.
    refused("own_access", lambda: end(a.scope.assignment_id))
    key = uuid4()
    ended_at = now()

    def stop() -> Done:
        return end_access(
            access, asha, a, key, wanted, AccessEnd(ended_at=ended_at, reason="left")
        )

    assert [stop().created, stop().created] == [True, False]
    with denied():
        access.read(cato, c, "session.read")
    assert access.held(cato) == ()
    refused("already_ended", lambda: end(wanted))

    # Two administrators who end each other at the same moment: one stays.
    third = ask(f"gita-{run}", "admin")
    decide(third)

    def out(pair: tuple[Binding, Binding]) -> str:
        by, target = pair
        try:
            end(target.scope.assignment_id, by=by)
        except PermissionError:
            return "denied"
        return "ended"

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(out, ((a, b), (b, a)))) == ["denied", "ended"]
    left = [x for x in (a, b) if access.held(x.subject)]
    assert len(left) == 1

    # The service has no other way to change any of this.
    with scoped_transaction(runtime, left[0].scope) as conn:
        with denied("42501"):
            conn.execute(text("UPDATE public.assignment SET revoked_at = NULL"))
    for table in ("access_request", "access_decision", "access_end"):
        with admin.connect() as conn, denied("55000"):
            conn.exec_driver_sql(f"DELETE FROM {table}")

    # Two roles of one account at one place leave the choice open, so it has none.
    (abroad,) = {SECOND.operator_id}
    with admin.begin() as conn:
        double = uuid4()
        conn.exec_driver_sql(
            "INSERT INTO principal VALUES (%s,%s,'demo',%s)",
            (abroad, double, str(double)),
        )
        for relation in ("capture", "billing"):
            conn.exec_driver_sql(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (abroad, uuid4(), double, SECOND.site_id, SECOND.entity_id, relation),
            )
    assert access.held(str(double)) == ()
    print("Verified access by two people, its end at once, races and isolation.")
