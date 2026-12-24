"""Nothing leaves before an administrator saw the notice, or after a switch-off."""

import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.release import RELEASE
from app.sessions.lifecycle import Refused
from app.usage import send
from app.usage.contracts import UsageDecision, UsageView
from app.usage.policy import UsagePolicy
from app.usage.service import choose_usage, last_week, read_usage
from tools.ci.services.identity import AVERY, BLAIR, PRIMARY

OPERATOR = PRIMARY.operator_id
HERE = UUID(int=145_001)
POLICY = UsagePolicy(destination="https://reports.example.invalid/v1")


class Collector:
    def __init__(self) -> None:
        self.bodies: list[dict[str, object]] = []
        self.status = 204
        self.client = httpx.Client(transport=httpx.MockTransport(self.take))

    def take(self, request: httpx.Request) -> httpx.Response:
        assert str(request.url) == POLICY.destination
        if self.status == 204:
            self.bodies.append(json.loads(request.content))
        return httpx.Response(self.status)


def verify(admin: Engine, runtime: Engine, reporter: Engine) -> None:
    grants = {}
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("""GRANT EXECUTE ON FUNCTION public.read_usage_reporting(),
                   public.choose_usage_reporting(boolean, bigint) TO scope_reader;
               GRANT USAGE ON SCHEMA public TO usage_reporter;
               GRANT EXECUTE ON FUNCTION public.usage_configured(boolean),
                   public.usage_prepare(text, text), public.usage_next(),
                   public.usage_sent(bigint), public.usage_renew() TO usage_reporter""")
        region = run(
            "SELECT region_id FROM site WHERE operator_id = %s AND id = %s",
            (OPERATOR, PRIMARY.site_id),
        ).one()[0]
        run(
            "INSERT INTO site VALUES (%s,%s,%s,'USAGE','UTC')", (OPERATOR, HERE, region)
        )
        for n, (person, role) in enumerate(((AVERY, "admin"), (BLAIR, "manager"))):
            grant = UUID(int=145_060 + n)
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,NULL,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (OPERATOR, grant, person, HERE, role),
            )
            grants[role] = Binding(
                subject=str(person), role=role,
                scope=Scope(OPERATOR, person, HERE, None, grant),
            )  # fmt: skip
    access = Access(runtime, "demo", tuple(grants.values()), FixedRoles())
    boss = grants["admin"]
    collector = Collector()

    def look() -> UsageView:
        return read_usage(access, boss.subject, boss, POLICY)

    def choose(on: bool, seen: int) -> None:
        body = UsageDecision(chosen_at=datetime.now(UTC), reporting=on, seen=seen)
        choose_usage(access, boss.subject, boss, uuid4(), body, POLICY)

    release = RELEASE

    def go(policy: UsagePolicy = POLICY) -> int:
        return send.send_due(reporter, collector.client, policy, release)

    def age(days: int) -> None:
        with admin.begin() as conn:
            conn.exec_driver_sql(
                "UPDATE usage_choice SET made_at = made_at - make_interval(days => %s)",
                (days,),
            )

    # Nobody saw the notice, so nothing is even prepared.
    assert look().choice is None and go() == 0 and not collector.bodies
    assert not look().reports
    manager = grants["manager"]
    try:
        read_usage(access, manager.subject, manager, POLICY)
    except PermissionError:
        pass
    else:
        raise AssertionError("A manager read the setting")

    # Without an address nothing is prepared either.
    choose(True, 0)
    assert go(UsagePolicy()) == 0 and not look().reports
    assert go() == 1 and go() == 0
    first = collector.bodies[0]
    assert first == {
        "schema_version": 1,
        "deployment_id": str(look().preview[0].deployment_id),
        "deployment_type": "self_hosted",
        "release": RELEASE,
        "event": "install",
    }
    # The present week is not over, and earlier ones are never made up for.
    age(3)
    choose_day = look().choices[0].made_at.date()
    week = last_week(datetime.now(UTC).date())
    assert (go() == 1) == (choose_day <= week)
    age(14)
    go()
    assert go() == 0
    weekly = [b for b in collector.bodies if b["event"] == "week"]
    assert len(weekly) == 1 and weekly[0]["week_start"] == str(week)
    # Everything recorded here is synthetic, and that never counts as use.
    assert weekly[0]["scan_used"] is False

    # An upgrade during an outage waits, and switching off clears it.
    release = "9.9.9"
    collector.status = 503
    assert go() == 0
    assert look().reports[0].report.event == "upgrade"
    seen = look().choice
    assert seen is not None
    choose(False, 0)
    collector.status = 204
    before = len(collector.bodies)
    assert go() == 0 and len(collector.bodies) == before
    assert look().reports[0].cleared_at is not None
    # The configuration cannot switch on what a person switched off.
    assert go(POLICY.model_copy(update={"reporting": "on"})) == 0
    try:
        choose(True, seen.choice)
    except Refused as error:
        assert error.code == "usage_changed"
    else:
        raise AssertionError("An outdated screen switched reports on")
    # Back on: the present version, and no week from the time it was off.
    now = look().choice
    assert now is not None
    choose(True, now.choice)
    assert go() == 1 and collector.bodies[-1]["release"] == "9.9.9"
    assert go(POLICY.model_copy(update={"reporting": "off"})) == 0
    latest = look().choice
    assert latest is not None
    assert (latest.reporting, latest.source) == (False, "configuration")
    now = look().choice
    assert now is not None
    choose(True, now.choice)
    release = RELEASE

    # A restored copy keeps the number. A parallel copy gets its own and asks again.
    old = look().preview[0].deployment_id
    with reporter.begin() as conn:
        fresh: UUID = conn.exec_driver_sql("SELECT usage_renew()").scalar_one()
    assert fresh != old and look().choice is None
    before = len(collector.bodies)
    assert go() == 0 and len(collector.bodies) == before

    # The login of the reporter reads nothing else.
    for table in ("care_session", "usage_report", "installation"):
        with reporter.connect() as conn:
            try:
                conn.exec_driver_sql(f"SELECT * FROM {table}")
            except Exception as error:
                assert "permission denied" in str(error), error
            else:
                raise AssertionError(f"The reporter read {table}")

    print("Verified that only allowed reports leave, and none after a switch-off.")
