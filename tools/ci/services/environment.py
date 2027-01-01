"""Exercise the real development stack in a unique disposable Compose project."""

import base64
import hashlib
import os
import re
import secrets
import subprocess
import sys
import time
from html.parser import HTMLParser
from http.cookiejar import CookieJar, DefaultCookiePolicy
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[3]
DEMO_CALLBACK = "http://127.0.0.1:8765/callback"
CLIENT_ID = "di-care-local"


class LoginForm(HTMLParser):
    action: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "form" and attributes.get("id") == "kc-form-login":
            self.action = attributes.get("action")


def verify_oidc(oidc: str) -> None:
    assert urlsplit(oidc).hostname == "127.0.0.1"
    realm = f"{oidc}/realms/di-care-demo"
    with httpx.Client(timeout=15, trust_env=False) as discovery:
        metadata = discovery.get(f"{realm}/.well-known/openid-configuration")
        metadata.raise_for_status()
        provider = metadata.json()
        assert provider["issuer"] == realm
        for endpoint in (
            "authorization_endpoint",
            "token_endpoint",
            "userinfo_endpoint",
        ):
            assert provider[endpoint].startswith(realm + "/")
    for username, password, subject in (
        ("avery.demo", "demo-login-avery", "6eab261a-6fc6-4779-bd00-000000000001"),
        ("blair.demo", "demo-login-blair", "6eab261a-6fc6-4779-bd00-000000000002"),
    ):
        # Keycloak sets Secure cookies for trustworthy loopback origins.
        # CookieJar needs the same loopback exception as a browser.
        cookies = CookieJar(policy=DefaultCookiePolicy(secure_protocols=("http",)))
        with httpx.Client(timeout=15, trust_env=False, cookies=cookies) as client:
            verify_login(client, provider, username, password, subject)
    print("Verified both demo accounts with authorization code + PKCE and UserInfo.")


def verify_login(
    client: httpx.Client,
    provider: dict[str, str],
    username: str,
    password: str,
    subject: str,
) -> None:
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    state = secrets.token_urlsafe(24)
    login = client.get(
        provider["authorization_endpoint"],
        params={
            "client_id": CLIENT_ID,
            "redirect_uri": DEMO_CALLBACK,
            "scope": "openid",
            "response_type": "code",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
        },
    )
    login.raise_for_status()
    form = LoginForm()
    form.feed(login.text)
    assert form.action and form.action.startswith(provider["issuer"] + "/")
    submission = client.build_request(
        "POST", form.action, data={"username": username, "password": password}
    )
    client.cookies.set_cookie_header(submission)
    result = client.send(submission)
    if not result.is_redirect:
        forms = re.findall(r'<form[^>]*id="([^"]+)"', result.text)
        messages = re.findall(
            r'(?:kc-feedback-text[^>]*|class="instruction")>\s*([^<]+)', result.text
        )
        raise AssertionError(
            f"OIDC login did not redirect for {username}: HTTP {result.status_code}, "
            f"forms={forms}, messages={messages}"
        )
    redirect = urlsplit(result.headers["Location"])
    assert redirect._replace(query="", fragment="").geturl() == DEMO_CALLBACK
    params = parse_qs(redirect.query)
    assert params.get("state") == [state] and len(params.get("code", [])) == 1
    token = client.post(
        provider["token_endpoint"],
        data={
            "grant_type": "authorization_code",
            "client_id": CLIENT_ID,
            "redirect_uri": DEMO_CALLBACK,
            "code": params["code"][0],
            "code_verifier": verifier,
        },
    )
    assert token.status_code == 200, "OIDC code exchange failed"
    user = client.get(
        provider["userinfo_endpoint"],
        headers={"Authorization": f"Bearer {token.json()['access_token']}"},
    )
    assert user.status_code == 200 and user.json()["sub"] == subject


def wait_for_readiness(api: str, expected: int) -> None:
    with httpx.Client(timeout=10, trust_env=False) as client:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            result = client.get(f"{api}/ready")
            if result.status_code == expected:
                failed_dependency = expected == 503
                assert result.json() == {
                    "status": "unavailable" if failed_dependency else "ready",
                    "dependencies": {
                        "database": True,
                        "oidc": True,
                        "openfga": not failed_dependency,
                    },
                }
                assert client.get(f"{api}/health").json() == {"status": "ok"}
                return
            time.sleep(1)
    raise AssertionError(f"Readiness did not reach HTTP {expected}")


def main() -> None:
    project = f"di-care-smoke-{secrets.token_hex(8)}"
    env = {**os.environ, "DI_CARE_API_PORT": "0", "DI_CARE_OIDC_PORT": "0"}
    command = ("docker", "compose", "--env-file", ".env.example", "-p", project)

    def compose(
        *args: str, capture: bool = False, input_text: str | None = None
    ) -> str:
        print("> " + " ".join((*command, *args)), flush=True)
        return subprocess.run(
            (*command, *args),
            cwd=ROOT,
            env=env,
            check=True,
            capture_output=capture,
            input=input_text,
            encoding="utf-8",
        ).stdout

    try:
        compose("up", "--build", "--wait", "--wait-timeout", "180")
        api = "http://" + compose("port", "api", "8000", capture=True).strip()
        oidc = "http://" + compose("port", "oidc", "8080", capture=True).strip()
        wait_for_readiness(api, 200)
        verify_oidc(oidc)
        identity = (ROOT / "tools/ci/services/identity.py").read_text(encoding="utf-8")
        compose("exec", "-T", "api", "python", "-", "upgrade", input_text=identity)
        compose(
            "exec",
            "-T",
            "postgres",
            "bash",
            "-euo",
            "pipefail",
            "-c",
            "pg_dump -U demo -Fc scope_upgrade | pg_restore -U demo -e -d scope_restore",
        )
        compose("exec", "-T", "api", "python", "-", "restored", input_text=identity)
        roster_checks = (ROOT / "tests/components/roster/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        guard_checks = (
            ROOT / "tests/components/start-guard/verify_postgres.py"
        ).read_text(encoding="utf-8")
        truth_checks = (ROOT / "tests/components/counts/verify_truth.py").read_text(
            encoding="utf-8"
        )
        hold_upgrade = (ROOT / "tests/components/hold/verify_upgrade.py").read_text(
            encoding="utf-8"
        )
        count_upgrade = (ROOT / "tests/components/counts/verify_upgrade.py").read_text(
            encoding="utf-8"
        )
        fact_checks = (ROOT / "tests/components/recovery/verify_facts.py").read_text(
            encoding="utf-8"
        )
        cut_checks = (
            ROOT / "tests/components/recovery/verify_interrupted.py"
        ).read_text(encoding="utf-8")
        recorded = (ROOT / "tools/recovery/compare.py").read_text(encoding="utf-8")
        access_checks = (ROOT / "tests/components/sync/verify_truth.py").read_text(
            encoding="utf-8"
        )
        finance_checks = (
            ROOT / "tests/components/comparison/verify_truth.py"
        ).read_text(encoding="utf-8")
        safety_checks = (ROOT / "tests/components/hold/verify_safety.py").read_text(
            encoding="utf-8"
        )
        event_checks = (ROOT / "tests/components/events/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        pricing_checks = (
            ROOT / "tests/components/pricing/verify_postgres.py"
        ).read_text(encoding="utf-8")
        catalogue_checks = (
            ROOT / "tests/components/catalogue/verify_postgres.py"
        ).read_text(encoding="utf-8")
        session_checks = (
            ROOT / "tests/components/sessions/verify_postgres.py"
        ).read_text(encoding="utf-8")
        issue_checks = (ROOT / "tests/components/issue/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        count_checks = (ROOT / "tests/components/counts/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        comparison_checks = (
            ROOT / "tests/components/comparison/verify_postgres.py"
        ).read_text(encoding="utf-8")
        metric_checks = (
            ROOT / "tests/components/metrics/verify_postgres.py"
        ).read_text(encoding="utf-8")
        issue_upgrade = (ROOT / "tests/components/issue/verify_upgrade.py").read_text(
            encoding="utf-8"
        )
        summary_checks = (
            ROOT / "tests/components/summary/verify_postgres.py"
        ).read_text(encoding="utf-8")
        grant_checks = (ROOT / "tests/components/grants/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        hold_checks = (ROOT / "tests/components/hold/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        reading_checks = (
            ROOT / "tests/components/readings/verify_postgres.py"
        ).read_text(encoding="utf-8")
        stock_checks = (
            ROOT / "tests/components/availability/verify_postgres.py"
        ).read_text(encoding="utf-8")
        evidence_checks = (
            ROOT / "tests/components/readings/verify_evidence.py"
        ).read_text(encoding="utf-8")
        audit_checks = (ROOT / "tests/components/audit/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        people_checks = (ROOT / "tests/components/people/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        place_checks = (ROOT / "tests/components/places/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        replacement_checks = (
            ROOT / "tests/components/replacement/verify_postgres.py"
        ).read_text(encoding="utf-8")
        shipment_checks = (
            ROOT / "tests/components/shipments/verify_postgres.py"
        ).read_text(encoding="utf-8")
        later_checks = (ROOT / "tests/components/shipments/verify_later.py").read_text(
            encoding="utf-8"
        )
        stricter_checks = (
            ROOT / "tests/components/reuse/verify_stricter.py"
        ).read_text(encoding="utf-8")
        planning_checks = (
            ROOT / "tests/components/planning/verify_postgres.py"
        ).read_text(encoding="utf-8")
        walk_in_checks = (
            ROOT / "tests/components/walkins/verify_postgres.py"
        ).read_text(encoding="utf-8")
        usage_checks = (ROOT / "tests/components/usage/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        month_checks = (ROOT / "tests/components/monthly/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        name_checks = (ROOT / "tests/components/names/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        camera_checks = (ROOT / "tests/components/camera/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        briefing_checks = (
            ROOT / "tests/components/briefing/verify_postgres.py"
        ).read_text(encoding="utf-8")
        photo_checks = (ROOT / "tests/components/assist/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        scheme_checks = (ROOT / "tests/components/scheme/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        isolation_checks, page_checks, ledger_checks, outage_checks, shared_checks = (
            (ROOT / f"tests/components/{name}.py").read_text(encoding="utf-8")
            for name in (
                "isolation/verify_postgres",
                "isolation/verify_pages",
                "reconcile/verify_ledger",
                "sync/verify_outage",
                "network/verify_shared",
            )
        )
        seal_checks = (ROOT / "tests/components/receipts/verify_seals.py").read_text(
            encoding="utf-8"
        )
        receipt_checks = (
            ROOT / "tests/components/receipts/verify_postgres.py"
        ).read_text(encoding="utf-8")
        rate_checks = (ROOT / "tests/components/rates/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        hardware_checks = (
            ROOT / "tests/components/hardware/verify_postgres.py"
        ).read_text(encoding="utf-8")
        paper_checks = (
            ROOT / "tests/components/downtime/verify_postgres.py"
        ).read_text(encoding="utf-8")
        warehouse_checks = (
            ROOT / "tests/components/warehouse/verify_postgres.py"
        ).read_text(encoding="utf-8")
        opening_checks = (
            ROOT / "tests/components/opening/verify_postgres.py"
        ).read_text(encoding="utf-8")
        patient_checks = (
            ROOT / "tests/components/patients/verify_postgres.py"
        ).read_text(encoding="utf-8")
        reuse_checks = (ROOT / "tests/components/reuse/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        receiving_checks = (
            ROOT / "tests/components/receiving/verify_postgres.py"
        ).read_text(encoding="utf-8")
        claim_checks = (
            ROOT / "tests/components/conflicts/verify_postgres.py"
        ).read_text(encoding="utf-8")
        shift_checks = (
            ROOT / "tests/components/handover/verify_postgres.py"
        ).read_text(encoding="utf-8")
        replay_checks = (ROOT / "tests/components/sync/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        decision_checks = (
            ROOT / "tests/components/decisions/verify_postgres.py"
        ).read_text(encoding="utf-8")
        expense_checks = (
            ROOT / "tests/components/expenses/verify_postgres.py"
        ).read_text(encoding="utf-8")
        followup_checks = (
            ROOT / "tests/components/followup/verify_postgres.py"
        ).read_text(encoding="utf-8")
        digest_checks = (ROOT / "tests/components/digest/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        stock_replay = (ROOT / "tools/replay/stock.py").read_text(encoding="utf-8")
        reconcile_checks = (
            ROOT / "tests/components/reconcile/verify_postgres.py"
        ).read_text(encoding="utf-8")
        recompute_checks = (
            ROOT / "tests/components/recompute/verify_postgres.py"
        ).read_text(encoding="utf-8")
        receiver, erpnext = (
            (ROOT / f"tests/doubles/{name}.py").read_text(encoding="utf-8")
            for name in ("receiver", "erpnext")
        )
        # Run the roster proof against the disposable database seeded above.
        # The API image intentionally excludes the CI helpers and tests.
        roster_runner = f"""
import os, secrets, sys, types
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

identity = types.ModuleType("tools.ci.services.identity")
sys.modules[identity.__name__] = identity
exec(compile({identity!r}, "identity.py", "exec"), identity.__dict__)
checks = {{"__name__": "roster_check"}}
exec(compile({roster_checks!r}, "verify_postgres.py", "exec"), checks)
guard = {{"__name__": "guard_check"}}
exec(compile({guard_checks!r}, "guard_postgres.py", "exec"), guard)
events = {{"__name__": "events_check"}}
exec(compile({event_checks!r}, "events_postgres.py", "exec"), events)
pricing = {{"__name__": "pricing_check"}}
exec(compile({pricing_checks!r}, "pricing_postgres.py", "exec"), pricing)
catalogue = {{"__name__": "catalogue_check"}}
exec(compile({catalogue_checks!r}, "catalogue_postgres.py", "exec"), catalogue)
sessions = {{"__name__": "sessions_check"}}
exec(compile({session_checks!r}, "sessions_postgres.py", "exec"), sessions)
unnamed_waste = {{"__name__": "issue_upgrade"}}
exec(compile({issue_upgrade!r}, "issue_upgrade.py", "exec"), unnamed_waste)
issue = {{"__name__": "issue_check"}}
exec(compile({issue_checks!r}, "issue_postgres.py", "exec"), issue)
counts = {{"__name__": "counts_check"}}
exec(compile({count_checks!r}, "counts_postgres.py", "exec"), counts)
comparison = {{"__name__": "comparison_check"}}
exec(compile({comparison_checks!r}, "comparison_postgres.py", "exec"), comparison)
grants = {{"__name__": "grants_check"}}
exec(compile({grant_checks!r}, "grants_postgres.py", "exec"), grants)
hold = {{"__name__": "hold_check"}}
exec(compile({hold_checks!r}, "hold_postgres.py", "exec"), hold)
readings = {{"__name__": "reading_check"}}
exec(compile({reading_checks!r}, "reading_postgres.py", "exec"), readings)
stock = {{"__name__": "stock_check"}}
exec(compile({stock_checks!r}, "stock_postgres.py", "exec"), stock)
evidence = {{"__name__": "evidence_check"}}
exec(compile({evidence_checks!r}, "evidence_postgres.py", "exec"), evidence)
audits = {{"__name__": "audit_check"}}
exec(compile({audit_checks!r}, "audit_postgres.py", "exec"), audits)
truth = {{"__name__": "truth_check"}}
exec(compile({truth_checks!r}, "truth_postgres.py", "exec"), truth)
compared = types.ModuleType("tools.recovery.compare")
sys.modules[compared.__name__] = compared
exec(compile({recorded!r}, "compare.py", "exec"), compared.__dict__)
hold_before = {{"__name__": "hold_upgrade"}}
exec(compile({hold_upgrade!r}, "hold_upgrade.py", "exec"), hold_before)
counts_before = {{"__name__": "count_upgrade"}}
exec(compile({count_upgrade!r}, "count_upgrade.py", "exec"), counts_before)
backed_up = {{"__name__": "backup_check"}}
exec(compile({fact_checks!r}, "backup_postgres.py", "exec"), backed_up)
cut_off = {{"__name__": "cut_check"}}
exec(compile({cut_checks!r}, "cut_postgres.py", "exec"), cut_off)
access_again = {{"__name__": "access_again_check"}}
exec(compile({access_checks!r}, "access_postgres.py", "exec"), access_again)
double = types.ModuleType("tests.doubles.receiver")
sys.modules[double.__name__] = double
exec(compile({receiver!r}, "receiver.py", "exec"), double.__dict__)
double = types.ModuleType("tests.doubles.erpnext")
sys.modules[double.__name__] = double
exec(compile({erpnext!r}, "erpnext.py", "exec"), double.__dict__)
finance = {{"__name__": "finance_check"}}
exec(compile({finance_checks!r}, "finance_postgres.py", "exec"), finance)
safety = {{"__name__": "safety_check"}}
exec(compile({safety_checks!r}, "safety_postgres.py", "exec"), safety)
people = {{"__name__": "people_check"}}
exec(compile({people_checks!r}, "people_postgres.py", "exec"), people)
places = {{"__name__": "place_check"}}
exec(compile({place_checks!r}, "place_postgres.py", "exec"), places)
reuse = {{"__name__": "reuse_check"}}
exec(compile({reuse_checks!r}, "reuse_postgres.py", "exec"), reuse)
isolation, pages = {{"__name__": "isolation_check"}}, {{"__name__": "page_check"}}
ledger_check, outage = {{"__name__": "ledger_check"}}, {{"__name__": "outage_check"}}
exec(compile({ledger_checks!r}, "ledger_postgres.py", "exec"), ledger_check)
exec(compile({outage_checks!r}, "outage_postgres.py", "exec"), outage)
shared = {{"__name__": "shared_check"}}
exec(compile({shared_checks!r}, "shared_postgres.py", "exec"), shared)
exec(compile({isolation_checks!r}, "isolation_postgres.py", "exec"), isolation)
exec(compile({page_checks!r}, "isolation_pages.py", "exec"), pages)
seals = {{"__name__": "seal_check"}}
exec(compile({seal_checks!r}, "seal_postgres.py", "exec"), seals)
patients = {{"__name__": "patient_check"}}
exec(compile({patient_checks!r}, "patient_postgres.py", "exec"), patients)
opening = {{"__name__": "opening_check"}}
exec(compile({opening_checks!r}, "opening_postgres.py", "exec"), opening)
replacement = {{"__name__": "replacement_check"}}
exec(compile({replacement_checks!r}, "replacement_postgres.py", "exec"), replacement)
warehouse = {{"__name__": "warehouse_check"}}
exec(compile({warehouse_checks!r}, "warehouse_postgres.py", "exec"), warehouse)
shipments = {{"__name__": "shipment_check"}}
exec(compile({shipment_checks!r}, "shipment_postgres.py", "exec"), shipments)
present_state = {{"__name__": "later_check"}}
exec(compile({later_checks!r}, "later_postgres.py", "exec"), present_state)
stricter = {{"__name__": "stricter_check"}}
exec(compile({stricter_checks!r}, "stricter_postgres.py", "exec"), stricter)
planning = {{"__name__": "planning_check"}}
exec(compile({planning_checks!r}, "planning_postgres.py", "exec"), planning)
walk_ins = {{"__name__": "walk_in_check"}}
exec(compile({walk_in_checks!r}, "walk_in_postgres.py", "exec"), walk_ins)
paper = {{"__name__": "paper_check"}}
exec(compile({paper_checks!r}, "paper_postgres.py", "exec"), paper)
hardware = {{"__name__": "hardware_check"}}
exec(compile({hardware_checks!r}, "hardware_postgres.py", "exec"), hardware)
rates = {{"__name__": "rate_check"}}
exec(compile({rate_checks!r}, "rate_postgres.py", "exec"), rates)
receipts = {{"__name__": "receipt_check"}}
exec(compile({receipt_checks!r}, "receipt_postgres.py", "exec"), receipts)
schemes = {{"__name__": "scheme_check"}}
exec(compile({scheme_checks!r}, "scheme_postgres.py", "exec"), schemes)
photos = {{"__name__": "photo_check"}}
exec(compile({photo_checks!r}, "photo_postgres.py", "exec"), photos)
briefings = {{"__name__": "briefing_check"}}
exec(compile({briefing_checks!r}, "briefing_postgres.py", "exec"), briefings)
cameras = {{"__name__": "camera_check"}}
exec(compile({camera_checks!r}, "camera_postgres.py", "exec"), cameras)
monthly = {{"__name__": "month_check"}}
exec(compile({month_checks!r}, "month_postgres.py", "exec"), monthly)
names = {{"__name__": "name_check"}}
exec(compile({name_checks!r}, "name_postgres.py", "exec"), names)
usage = {{"__name__": "usage_check"}}
exec(compile({usage_checks!r}, "usage_postgres.py", "exec"), usage)
receiving = {{"__name__": "receiving_check"}}
exec(compile({receiving_checks!r}, "receiving_postgres.py", "exec"), receiving)
claims = {{"__name__": "claim_check"}}
exec(compile({claim_checks!r}, "claim_postgres.py", "exec"), claims)
shifts = {{"__name__": "shift_check"}}
exec(compile({shift_checks!r}, "shift_postgres.py", "exec"), shifts)
replay = {{"__name__": "replay_check"}}
exec(compile({replay_checks!r}, "replay_postgres.py", "exec"), replay)
decisions = {{"__name__": "decision_check"}}
exec(compile({decision_checks!r}, "decision_postgres.py", "exec"), decisions)
expenses = {{"__name__": "expense_check"}}
exec(compile({expense_checks!r}, "expense_postgres.py", "exec"), expenses)
followup = {{"__name__": "followup_check"}}
exec(compile({followup_checks!r}, "followup_postgres.py", "exec"), followup)
digests = {{"__name__": "digest_check"}}
exec(compile({digest_checks!r}, "digest_postgres.py", "exec"), digests)
history = types.ModuleType("tools.replay.stock")
sys.modules[history.__name__] = history
exec(compile({stock_replay!r}, "stock_replay.py", "exec"), history.__dict__)
reconcile = {{"__name__": "reconcile_check"}}
exec(compile({reconcile_checks!r}, "reconcile_postgres.py", "exec"), reconcile)
recompute = {{"__name__": "recompute_check"}}
exec(compile({recompute_checks!r}, "recompute_postgres.py", "exec"), recompute)
summary = {{"__name__": "summary_check"}}
exec(compile({summary_checks!r}, "summary_postgres.py", "exec"), summary)
metrics = {{"__name__": "metric_check"}}
exec(compile({metric_checks!r}, "metric_postgres.py", "exec"), metrics)
source = make_url(os.environ["DATABASE_URL"])
assert source.host == "postgres" and source.database == "di_care"
with create_engine(source, isolation_level="AUTOCOMMIT").connect() as conn:
    conn.exec_driver_sql("CREATE DATABASE scope_roster TEMPLATE scope_upgrade")
url = source.set(database="scope_roster")
os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
cfg = Config("alembic.ini")
command.upgrade(cfg, "0004")
command.downgrade(cfg, "0003")
command.upgrade(cfg, "0004")
password = secrets.token_hex(24)
with create_engine(source, isolation_level="AUTOCOMMIT").connect() as conn:
    conn.exec_driver_sql(f"ALTER ROLE scope_reader PASSWORD '{{password}}'")
admin = create_engine(url)
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=1, max_overflow=0)
checks["verify"](admin, runtime)
command.upgrade(cfg, "0005")
command.downgrade(cfg, "0004")
command.upgrade(cfg, "0005")
guard["verify"](admin, runtime)
runtime.dispose()
command.upgrade(cfg, "0006")
command.downgrade(cfg, "0005")
command.upgrade(cfg, "0006")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=2, max_overflow=0)
events["verify"](admin, runtime)
command.upgrade(cfg, "0007")
command.downgrade(cfg, "0006")
command.upgrade(cfg, "0007")
pricing["verify"](admin, runtime)
command.upgrade(cfg, "0008")
command.downgrade(cfg, "0007")
command.upgrade(cfg, "0008")
catalogue["verify"](admin, runtime)
runtime.dispose()
def bookings():
    with admin.connect() as conn:
        return conn.exec_driver_sql("SELECT booking_id, fingerprint FROM external_booking ORDER BY 1").all()
def raw_bookings():
    with admin.connect() as conn:
        return conn.exec_driver_sql("SELECT operator_id, site_id, entity_id, source, source_booking_id, fingerprint FROM external_booking ORDER BY 1,2,3,4,5").all()
original = raw_bookings()
command.upgrade(cfg, "0009")
identities = bookings()
assert len(identities) == len(original) == len({{row[0] for row in identities}}) > 0
command.downgrade(cfg, "0008")
assert raw_bookings() == original
command.upgrade(cfg, "0009")
assert bookings() == identities and raw_bookings() == original
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=4, max_overflow=0)
# The application asks these since 0035. Before that, there are no walk-ins.
with admin.begin() as conn:
    conn.exec_driver_sql("CREATE FUNCTION public.match_walk_ins(text[], uuid[], text[], uuid) RETURNS SETOF text LANGUAGE sql AS 'SELECT NULL::text WHERE false'")
    conn.exec_driver_sql("CREATE FUNCTION public.walk_in_sessions(text[]) RETURNS TABLE (source_booking_id text, id uuid) LANGUAGE sql AS 'SELECT NULL::text, NULL::uuid WHERE false'")
sessions["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0008")
except Exception as error:
    assert "Sessions exist" in str(error), error
else:
    raise AssertionError("Downgrade erased accepted sessions")
with admin.connect() as conn:
    assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0009"
    assert conn.exec_driver_sql("SELECT relforcerowsecurity FROM pg_class WHERE oid='care_session'::regclass").scalar_one()
unnamed_waste["verify"](admin, lambda: command.upgrade(cfg, "0010"))
command.upgrade(cfg, "0010")
command.downgrade(cfg, "0009")
with admin.connect() as conn:
    assert conn.exec_driver_sql("SELECT to_regclass('stock_movement')").scalar_one() is None
command.upgrade(cfg, "0010")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=4, max_overflow=0)
issue["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0009")
except Exception as error:
    assert "Uses exist" in str(error), error
else:
    raise AssertionError("Downgrade erased accepted uses")
with admin.connect() as conn:
    assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0010"
    assert conn.exec_driver_sql("SELECT relforcerowsecurity FROM pg_class WHERE oid='serial_use'::regclass").scalar_one()
def ledger():
    with admin.connect() as conn:
        return conn.exec_driver_sql("SELECT count(*), sum(qty_signed) FROM stock_movement").one()
moved = ledger()
command.upgrade(cfg, "0011")
command.downgrade(cfg, "0010")
command.upgrade(cfg, "0011")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=4, max_overflow=0)
counts["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0010")
except Exception as error:
    assert "Counts exist" in str(error), error
else:
    raise AssertionError("Downgrade erased accepted counts")
with admin.connect() as conn:
    assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0011"
    assert conn.exec_driver_sql("SELECT relforcerowsecurity FROM pg_class WHERE oid='count_snapshot'::regclass").scalar_one()
moved = ledger()
command.upgrade(cfg, "0012")
command.downgrade(cfg, "0011")
command.upgrade(cfg, "0012")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=4, max_overflow=0)
comparison["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0011")
except Exception as error:
    assert "Comparisons exist" in str(error), error
else:
    raise AssertionError("Downgrade erased billing comparisons")
with admin.connect() as conn:
    assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0012"
    assert conn.exec_driver_sql("SELECT relforcerowsecurity FROM pg_class WHERE oid='comparison_case'::regclass").scalar_one()
moved = ledger()
command.upgrade(cfg, "0013")
command.downgrade(cfg, "0012")
command.upgrade(cfg, "0013")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=4, max_overflow=0)
metrics["verify"](admin, runtime)
runtime.dispose()
assert ledger() == moved
try:
    command.downgrade(cfg, "0012")
except Exception as error:
    assert "Metric runs exist" in str(error), error
else:
    raise AssertionError("Downgrade erased metric runs")
with admin.connect() as conn:
    assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0013"
    assert conn.exec_driver_sql("SELECT relforcerowsecurity FROM pg_class WHERE oid='metric_run'::regclass").scalar_one()
moved = ledger()
command.upgrade(cfg, "0014")
command.downgrade(cfg, "0013")
command.upgrade(cfg, "0014")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
grants["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0013")
except Exception as error:
    assert "Cover was revoked or proofs exist" in str(error), error
else:
    raise AssertionError("Downgrade erased ended cover")
with admin.connect() as conn:
    assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0014"
    assert conn.exec_driver_sql("SELECT relforcerowsecurity FROM pg_class WHERE oid='step_up_proof'::regclass").scalar_one()
moved = ledger()
# The application asks this since 0027. Before that, nothing answers.
with admin.begin() as conn:
    conn.exec_driver_sql("CREATE FUNCTION public.loop_checks_current(uuid, uuid, text, uuid) RETURNS boolean LANGUAGE sql AS 'SELECT true'")
command.upgrade(cfg, "0015")
command.downgrade(cfg, "0014")
command.upgrade(cfg, "0015")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
# The application calls this since 0049. Before that, no hold had room for a name.
with admin.begin() as conn:
    conn.exec_driver_sql("CREATE FUNCTION public.name_hold_reader(uuid, uuid) RETURNS void LANGUAGE sql AS ''")
hold["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0014")
except Exception as error:
    assert "Holds exist" in str(error), error
else:
    raise AssertionError("Downgrade erased holds")
with admin.connect() as conn:
    assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0015"
    assert conn.exec_driver_sql("SELECT relforcerowsecurity FROM pg_class WHERE oid='loop_hold'::regclass").scalar_one()
moved = ledger()
command.upgrade(cfg, "0016")
command.downgrade(cfg, "0015")
command.upgrade(cfg, "0016")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
readings["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0015")
except Exception as error:
    assert "Readings exist, or faults" in str(error), error
else:
    raise AssertionError("Downgrade erased readings and releases")
with admin.connect() as conn:
    assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0016"
    assert conn.exec_driver_sql("SELECT relforcerowsecurity FROM pg_class WHERE oid='release_evidence'::regclass").scalar_one()
moved = ledger()
command.upgrade(cfg, "0017")
command.downgrade(cfg, "0016")
command.upgrade(cfg, "0017")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
stock["verify"](admin, runtime)
receiving["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0016")
except Exception as error:
    assert "Stock was reserved, held or moved" in str(error), error
else:
    raise AssertionError("Downgrade erased reservations, holds and transfers")
with admin.connect() as conn:
    assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0017"
    assert conn.exec_driver_sql("SELECT relforcerowsecurity FROM pg_class WHERE oid='transfer_leg'::regclass").scalar_one()
moved = ledger()
command.upgrade(cfg, "0018")
command.downgrade(cfg, "0017")
command.upgrade(cfg, "0018")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
claims["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0017")
except Exception as error:
    assert "Competing claims exist" in str(error), error
else:
    raise AssertionError("Downgrade erased contested evidence")
with admin.connect() as conn:
    assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0018"
    assert conn.exec_driver_sql("SELECT relforcerowsecurity FROM pg_class WHERE oid='serial_claim'::regclass").scalar_one()
moved = ledger()
command.upgrade(cfg, "0019")
command.downgrade(cfg, "0018")
command.upgrade(cfg, "0019")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
# The application reads this since 0050. Before that, nothing was ever absent.
with admin.begin() as conn:
    conn.exec_driver_sql("CREATE VIEW public.lot_stock WITH (security_invoker = true) AS SELECT *, 0::numeric AS absent FROM public.lot_availability; GRANT SELECT ON public.lot_stock TO scope_reader")
shifts["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0018")
except Exception as error:
    assert "Shift checks exist" in str(error), error
else:
    raise AssertionError("Downgrade erased shift checks and handover tasks")
with admin.connect() as conn:
    assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0019"
    assert conn.exec_driver_sql("SELECT relforcerowsecurity FROM pg_class WHERE oid='handover_task'::regclass").scalar_one()
moved = ledger()
command.upgrade(cfg, "0020")
command.downgrade(cfg, "0019")
command.upgrade(cfg, "0020")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
# The application asks this since 0052. Before that, no device had a proof.
with admin.begin() as conn:
    conn.exec_driver_sql("CREATE FUNCTION public.device_proven(uuid, text) RETURNS boolean LANGUAGE sql AS 'SELECT true'")
    conn.exec_driver_sql("CREATE FUNCTION public.reuse_block(uuid, timestamptz) RETURNS text LANGUAGE sql AS 'SELECT NULL::text'")
replay["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0019")
except Exception as error:
    assert "Device records exist" in str(error), error
else:
    raise AssertionError("Downgrade erased device records")
with admin.connect() as conn:
    assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0020"
    assert conn.exec_driver_sql("SELECT relforcerowsecurity FROM pg_class WHERE oid='sync_result'::regclass").scalar_one()
moved = ledger()
command.upgrade(cfg, "0021")
command.downgrade(cfg, "0020")
command.upgrade(cfg, "0021")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
# A summary asks which differences were still open, so it needs their decisions.
summary["verify"](admin, runtime)
decisions["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0020")
except Exception as error:
    assert "Stock decisions exist" in str(error), error
else:
    raise AssertionError("Downgrade erased stock decisions")
with admin.connect() as conn:
    assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0021"
    assert conn.exec_driver_sql("SELECT relforcerowsecurity FROM pg_class WHERE oid='adjustment'::regclass").scalar_one()
moved = ledger()
command.upgrade(cfg, "0022")
command.downgrade(cfg, "0021")
command.upgrade(cfg, "0022")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
expenses["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0021")
except Exception as error:
    assert "Expenses exist" in str(error), error
else:
    raise AssertionError("Downgrade erased expenses")
with admin.connect() as conn:
    assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0022"
    assert conn.exec_driver_sql("SELECT relforcerowsecurity FROM pg_class WHERE oid='expense'::regclass").scalar_one()
moved = ledger()
command.upgrade(cfg, "0023")
command.downgrade(cfg, "0022")
command.upgrade(cfg, "0023")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
followup["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0022")
except Exception as error:
    assert "Incidents exist" in str(error), error
else:
    raise AssertionError("Downgrade erased incidents")
with admin.connect() as conn:
    assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0023"
    assert conn.exec_driver_sql("SELECT relforcerowsecurity FROM pg_class WHERE oid='incident'::regclass").scalar_one()
moved = ledger()
command.upgrade(cfg, "0025")
command.downgrade(cfg, "0023")
command.upgrade(cfg, "0025")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
# The application asks this since 0051.
with admin.begin() as conn:
    later = open("db/migrations/comparison/0051.sql", encoding="utf-8").read()
    start = later.index("CREATE FUNCTION public.digest_superseded")
    conn.exec_driver_sql(later[start:later.index("$$;", start) + 3])
digests["verify"](admin, runtime)
reconcile["verify"](admin, runtime)
recompute["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0023")
except Exception as error:
    assert "Digests exist" in str(error), error
else:
    raise AssertionError("Downgrade erased digests")
with admin.begin() as conn:
    conn.exec_driver_sql("INSERT INTO read_audit (operator_id, site_id, actor_id, operation, object_ref, decision) SELECT operator_id, site_id, principal_id, 'listDigests', '', 'allowed' FROM assignment LIMIT 1")
try:
    command.downgrade(cfg, "0024")
except Exception as error:
    assert "Read audit exists" in str(error), error
else:
    raise AssertionError("Downgrade erased the read audit")
with admin.connect() as conn:
    assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0025"
    assert conn.exec_driver_sql("SELECT relforcerowsecurity FROM pg_class WHERE oid='digest_revision'::regclass").scalar_one()
command.upgrade(cfg, "0026")
command.downgrade(cfg, "0025")
command.upgrade(cfg, "0026")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
audits["verify"](admin, runtime)
with admin.begin() as conn:
    conn.exec_driver_sql("DROP FUNCTION public.loop_checks_current(uuid, uuid, text, uuid)")
command.upgrade(cfg, "0027")
command.downgrade(cfg, "0026")
command.upgrade(cfg, "0027")
evidence["verify"](admin, runtime)
runtime.dispose()
command.upgrade(cfg, "0028")
command.downgrade(cfg, "0027")
command.upgrade(cfg, "0028")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
people["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0027")
except Exception as error:
    assert "Access was given or ended here" in str(error), error
else:
    raise AssertionError("Downgrade erased who gave access")
command.upgrade(cfg, "0029")
command.downgrade(cfg, "0028")
command.upgrade(cfg, "0029")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
places["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0028")
except Exception as error:
    assert "Places were set up here" in str(error), error
else:
    raise AssertionError("Downgrade erased how places were made")
with admin.begin() as conn:
    conn.exec_driver_sql("DROP FUNCTION public.reuse_block(uuid, timestamptz)")
command.upgrade(cfg, "0030")
command.downgrade(cfg, "0029")
command.upgrade(cfg, "0030")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
reuse["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0029")
except Exception as error:
    assert "Reuse or a discard was recorded" in str(error), error
else:
    raise AssertionError("Downgrade erased who approved reuse")
command.upgrade(cfg, "0031")
command.downgrade(cfg, "0030")
command.upgrade(cfg, "0031")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
opening["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0030")
except Exception as error:
    assert "An opening count was recorded" in str(error), error
else:
    raise AssertionError("Downgrade erased a signed count")
command.upgrade(cfg, "0032")
command.downgrade(cfg, "0031")
command.upgrade(cfg, "0032")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
replacement["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0031")
except Exception as error:
    assert "A dialyzer was replaced during a session" in str(error), error
else:
    raise AssertionError("Downgrade erased a replaced dialyzer")
command.upgrade(cfg, "0033")
command.downgrade(cfg, "0032")
command.upgrade(cfg, "0033")
command.upgrade(cfg, "0034")
command.downgrade(cfg, "0033")
command.upgrade(cfg, "0034")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
warehouse["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0032")
except Exception as error:
    assert "goods were returned" in str(error), error
else:
    raise AssertionError("Downgrade erased a return")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
shipments["verify"](admin, runtime)
planning["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0033")
except Exception as error:
    assert "Labelled units were sent" in str(error), error
else:
    raise AssertionError("Downgrade erased a labelled transfer")
with admin.begin() as conn:
    conn.exec_driver_sql("DROP FUNCTION public.match_walk_ins(text[], uuid[], text[], uuid), public.walk_in_sessions(text[])")
command.upgrade(cfg, "0035")
command.downgrade(cfg, "0034")
command.upgrade(cfg, "0035")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
walk_ins["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0034")
except Exception as error:
    assert "A walk-in was recorded" in str(error), error
else:
    raise AssertionError("Downgrade erased a walk-in")
command.upgrade(cfg, "0036")
command.downgrade(cfg, "0035")
command.upgrade(cfg, "0036")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
paper["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0035")
except Exception as error:
    assert "A treatment was entered from paper" in str(error), error
else:
    raise AssertionError("Downgrade erased a treatment from paper")
command.upgrade(cfg, "0037")
command.downgrade(cfg, "0036")
command.upgrade(cfg, "0037")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
hardware["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0036")
except Exception as error:
    assert "Hardware is registered" in str(error), error
else:
    raise AssertionError("Downgrade erased registered hardware")
command.upgrade(cfg, "0038")
command.downgrade(cfg, "0037")
command.upgrade(cfg, "0038")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
rates["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0037")
except Exception as error:
    assert "Rate changes exist" in str(error), error
else:
    raise AssertionError("Downgrade erased approved rates")
command.upgrade(cfg, "0039")
command.downgrade(cfg, "0038")
command.upgrade(cfg, "0039")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
receipts["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0038")
except Exception as error:
    assert "Receipts exist" in str(error), error
else:
    raise AssertionError("Downgrade erased receipts")
command.upgrade(cfg, "0040")
command.downgrade(cfg, "0039")
command.upgrade(cfg, "0040")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
schemes["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0039")
except Exception as error:
    assert "Scheme files exist" in str(error), error
else:
    raise AssertionError("Downgrade erased scheme files")
command.upgrade(cfg, "0041")
command.downgrade(cfg, "0040")
command.upgrade(cfg, "0041")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=7, max_overflow=0)
photos["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0040")
except Exception as error:
    assert "Photo readings exist" in str(error), error
else:
    raise AssertionError("Downgrade erased photo readings")
command.upgrade(cfg, "0042")
command.downgrade(cfg, "0041")
command.upgrade(cfg, "0042")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
briefings["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0041")
except Exception as error:
    assert "Drafted texts exist" in str(error), error
else:
    raise AssertionError("Downgrade erased drafted texts")
command.upgrade(cfg, "0043")
command.downgrade(cfg, "0042")
command.upgrade(cfg, "0043")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
cameras["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0042")
except Exception as error:
    assert "Camera images exist" in str(error), error
else:
    raise AssertionError("Downgrade erased camera images")
command.upgrade(cfg, "0044")
command.downgrade(cfg, "0043")
command.upgrade(cfg, "0044")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
names["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0043")
except Exception as error:
    assert "Names exist" in str(error), error
else:
    raise AssertionError("Downgrade erased names")
command.upgrade(cfg, "0045")
command.downgrade(cfg, "0044")
command.upgrade(cfg, "0045")
with admin.begin() as conn:
    conn.exec_driver_sql(f"CREATE ROLE usage_reporter LOGIN PASSWORD '{{password}}'")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
reporter = create_engine(url.set(username="usage_reporter", password=password), pool_size=2)
usage["verify"](admin, runtime, reporter)
runtime.dispose()
reporter.dispose()
try:
    command.downgrade(cfg, "0044")
except Exception as error:
    assert "A choice about reports exists" in str(error), error
else:
    raise AssertionError("Downgrade erased the choice about reports")
command.upgrade(cfg, "0046")
command.downgrade(cfg, "0045")
command.upgrade(cfg, "0046")
command.upgrade(cfg, "0047")
command.downgrade(cfg, "0046")
command.upgrade(cfg, "0047")
command.upgrade(cfg, "0048")
command.downgrade(cfg, "0047")
command.upgrade(cfg, "0048")
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
monthly["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0047")
except Exception as error:
    assert "Totals of a month exist" in str(error), error
else:
    raise AssertionError("Downgrade erased the totals of a month")
# An installation of this version with everything so far, in a database of its own.
admin.dispose()
with create_engine(source, isolation_level="AUTOCOMMIT").connect() as conn:
    conn.exec_driver_sql("CREATE DATABASE scope_cut TEMPLATE scope_roster")
filled = create_engine(url.set(database="scope_cut"))
with filled.begin() as conn:
    conn.exec_driver_sql("DROP VIEW public.lot_stock; DROP FUNCTION public.digest_superseded(date, integer), public.device_proven(uuid, text), public.name_hold_reader(uuid, uuid)")
os.environ["DATABASE_URL"] = filled.url.render_as_string(hide_password=False)
cut_off["verify"](filled, lambda: command.upgrade(cfg, "head"))
filled.dispose()
os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
with create_engine(source, isolation_level="AUTOCOMMIT").connect() as conn:
    conn.exec_driver_sql("DROP DATABASE scope_cut")
moved = ledger()
with admin.begin() as conn:
    conn.exec_driver_sql("DROP FUNCTION public.name_hold_reader(uuid, uuid)")
hold_before["verify"](admin, lambda: command.upgrade(cfg, "0049"), lambda: command.downgrade(cfg, "0048"))
command.downgrade(cfg, "0048")
command.upgrade(cfg, "0049")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
safety["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0048")
except Exception as error:
    assert "Holds name more people" in str(error), error
else:
    raise AssertionError("Downgrade erased who recorded a hold")
with admin.begin() as conn:
    conn.exec_driver_sql("DROP VIEW public.lot_stock")
moved = ledger()
counts_before["verify"](admin, lambda: command.upgrade(cfg, "0050"), lambda: command.downgrade(cfg, "0049"))
command.upgrade(cfg, "0050")
command.downgrade(cfg, "0049")
command.upgrade(cfg, "0050")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
with admin.begin() as conn:
    conn.exec_driver_sql("GRANT SELECT ON public.lot_stock TO scope_reader")
truth["verify"](admin, runtime)
runtime.dispose()
with admin.begin() as conn:
    conn.exec_driver_sql("DROP FUNCTION public.digest_superseded(date, integer)")
moved = ledger()
command.upgrade(cfg, "0051")
command.downgrade(cfg, "0050")
command.upgrade(cfg, "0051")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
with admin.begin() as conn:
    conn.exec_driver_sql("GRANT EXECUTE ON FUNCTION public.digest_superseded(date, integer) TO scope_reader")
finance["verify"](admin, runtime)
runtime.dispose()
with admin.begin() as conn:
    conn.exec_driver_sql("DROP FUNCTION public.device_proven(uuid, text)")
moved = ledger()
command.upgrade(cfg, "0052")
command.downgrade(cfg, "0051")
command.upgrade(cfg, "0052")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
with admin.begin() as conn:
    conn.exec_driver_sql("GRANT EXECUTE ON FUNCTION public.device_proven(uuid, text), public.account_assignments(text, text) TO scope_reader")
access_again["verify"](admin, runtime)
backed_up["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0051")
except Exception as error:
    assert "Devices have a proof" in str(error), error
else:
    raise AssertionError("Downgrade erased the proof of a device")
moved = ledger()
command.upgrade(cfg, "0053")
command.downgrade(cfg, "0052")
command.upgrade(cfg, "0053")
assert ledger() == moved
runtime = create_engine(url.set(username="scope_reader", password=password), pool_size=5, max_overflow=0)
patients["verify"](admin, runtime)
seals["verify"](admin, runtime)
command.upgrade(cfg, "0054")
command.downgrade(cfg, "0053")
command.upgrade(cfg, "0055")
command.downgrade(cfg, "0054")
command.upgrade(cfg, "0056")
command.downgrade(cfg, "0055")
command.upgrade(cfg, "0056")
present_state["verify"](admin, runtime)
command.upgrade(cfg, "0057")
command.downgrade(cfg, "0056")
command.upgrade(cfg, "0057")
command.upgrade(cfg, "0058")
command.downgrade(cfg, "0057")
command.upgrade(cfg, "0058")
access_again["guessable_proof"](admin, runtime)
stricter["verify"](admin, runtime)
outage["verify"](admin, runtime)
shared["verify"](admin, runtime)
ledger_check["verify"](admin, runtime)
isolation["verify"](admin, runtime)
pages["verify"](admin, runtime)
runtime.dispose()
try:
    command.downgrade(cfg, "0052")
except Exception as error:
    assert "Key changes are recorded" in str(error), error
else:
    raise AssertionError("Downgrade erased the record of a key change")
with create_engine(source, isolation_level="AUTOCOMMIT").connect() as conn:
    conn.exec_driver_sql("CREATE DATABASE scope_roster_restore")
admin.dispose()
print("Verified scoped roster previews, start guard, command receipts, session outcomes, serial uses, counts, billing comparisons, weekly metrics and migration rollback on PostgreSQL.")
"""
        compose("exec", "-T", "api", "python", "-", input_text=roster_runner)
        # The five made-up centres, on a database of their own.
        demo_checks = (ROOT / "tests/components/demo/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        view_checks = (ROOT / "tests/components/network/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        prepared_checks = (
            ROOT / "tests/components/network/verify_prepared.py"
        ).read_text(encoding="utf-8")
        burst_checks = (ROOT / "tests/components/sync/verify_burst.py").read_text(
            encoding="utf-8"
        )
        burst_tool = (ROOT / "tools/scale/burst.py").read_text(encoding="utf-8")
        demo_runner = f"""
import os, secrets, sys, types
sys.path.insert(0, "/srv/di-care")
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
source = make_url(os.environ["DATABASE_URL"])
assert source.host == "postgres" and source.database == "di_care"
password = secrets.token_hex(24)
with create_engine(source, isolation_level="AUTOCOMMIT").connect() as conn:
    conn.exec_driver_sql("CREATE DATABASE demo_centres")
    conn.exec_driver_sql(f"CREATE ROLE demo_app LOGIN PASSWORD '{{password}}'")
url = source.set(database="demo_centres")
os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
from alembic import command
from alembic.config import Config
command.upgrade(Config("alembic.ini"), "head")
checks = {{"__name__": "demo_check"}}
exec(compile({demo_checks!r}, "demo_postgres.py", "exec"), checks)
runtime = create_engine(url.set(username="demo_app", password=password), pool_size=8)
checks["verify"](create_engine(url), runtime, "demo_app")
view = {{"__name__": "network_check"}}
exec(compile({view_checks!r}, "network_postgres.py", "exec"), view)
view["verify"](create_engine(url), runtime)
for name in ("tools.ci", "tools.ci.services"):
    sys.modules[name] = types.ModuleType(name)
helpers = types.ModuleType("tools.ci.services.identity")
sys.modules[helpers.__name__] = helpers
exec(compile({identity!r}, "identity.py", "exec"), helpers.__dict__)
ready = {{"__name__": "prepared_check"}}
exec(compile({prepared_checks!r}, "prepared_postgres.py", "exec"), ready)
ready["verify"](create_engine(url), runtime, "demo_app")
sys.modules["tools.scale"] = types.ModuleType("tools.scale")
sender = types.ModuleType("tools.scale.burst")
sys.modules[sender.__name__] = sender
exec(compile({burst_tool!r}, "burst.py", "exec"), sender.__dict__)
sent = {{"__name__": "burst_check"}}
exec(compile({burst_checks!r}, "burst_postgres.py", "exec"), sent)
sent["verify"](create_engine(url), runtime)
"""
        compose("exec", "-T", "api", "python", "-", input_text=demo_runner)
        # An empty database, set up with the commands of the install guide.
        setup_checks = (ROOT / "tests/components/setup/verify_postgres.py").read_text(
            encoding="utf-8"
        )
        setup_runner = f"""
import os, sys
sys.path.insert(0, "/srv/di-care")
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
source = make_url(os.environ["DATABASE_URL"])
assert source.host == "postgres" and source.database == "di_care"
with create_engine(source, isolation_level="AUTOCOMMIT").connect() as conn:
    conn.exec_driver_sql("CREATE DATABASE first_centre")
url = source.set(database="first_centre")
os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
checks = {{"__name__": "setup_check"}}
exec(compile({setup_checks!r}, "setup_postgres.py", "exec"), checks)
checks["verify"](create_engine(url))
"""
        compose("exec", "-T", "api", "python", "-", input_text=setup_runner)
        # The registry of the project, in a database of its own.
        registry_checks = (
            ROOT / "tests/components/collector/verify_postgres.py"
        ).read_text(encoding="utf-8")
        registry_runner = f"""
import os, sys
sys.path.insert(0, "/srv/di-care")
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
source = make_url(os.environ["DATABASE_URL"])
assert source.host == "postgres" and source.database == "di_care"
with create_engine(source, isolation_level="AUTOCOMMIT").connect() as conn:
    conn.exec_driver_sql("CREATE DATABASE usage_registry")
checks = {{"__name__": "registry_check"}}
exec(compile({registry_checks!r}, "registry_postgres.py", "exec"), checks)
checks["verify"](create_engine(source.set(database="usage_registry")))
"""
        compose("exec", "-T", "api", "python", "-", input_text=registry_runner)
        # Restore the finished journey elsewhere and compare every business row.
        compose(
            "exec",
            "-T",
            "postgres",
            "bash",
            "-euo",
            "pipefail",
            "-c",
            "pg_dump -U demo -Fc scope_roster | pg_restore -U demo -e -d scope_roster_restore",
        )
        compose(
            "exec",
            "-T",
            "api",
            "python",
            "-",
            input_text=(ROOT / "tests/components/sessions/verify_restore.py").read_text(
                encoding="utf-8"
            ),
        )
        http_checks = (ROOT / "tests/components/identity/verify_http.py").read_text(
            encoding="utf-8"
        )
        compose("exec", "-T", "api", "python", "-", input_text=http_checks)
        session_http = (ROOT / "tests/components/sessions/verify_http.py").read_text(
            encoding="utf-8"
        )
        hold_http = (ROOT / "tests/components/hold/verify_http.py").read_text(
            encoding="utf-8"
        )
        stock_http = (ROOT / "tests/components/availability/verify_http.py").read_text(
            encoding="utf-8"
        )
        claim_http = (ROOT / "tests/components/conflicts/verify_http.py").read_text(
            encoding="utf-8"
        )
        shift_http = (ROOT / "tests/components/handover/verify_http.py").read_text(
            encoding="utf-8"
        )
        replay_http = (ROOT / "tests/components/sync/verify_http.py").read_text(
            encoding="utf-8"
        )
        decision_http = (ROOT / "tests/components/decisions/verify_http.py").read_text(
            encoding="utf-8"
        )
        expense_http = (ROOT / "tests/components/expenses/verify_http.py").read_text(
            encoding="utf-8"
        )
        followup_http = (ROOT / "tests/components/followup/verify_http.py").read_text(
            encoding="utf-8"
        )
        read_http = (ROOT / "tests/components/reads/verify_http.py").read_text(
            encoding="utf-8"
        )
        digest_http = (ROOT / "tests/components/digest/verify_http.py").read_text(
            encoding="utf-8"
        )
        issue_http = (ROOT / "tests/components/issue/verify_http.py").read_text(
            encoding="utf-8"
        )
        count_http = (ROOT / "tests/components/counts/verify_http.py").read_text(
            encoding="utf-8"
        )
        summary_http = (ROOT / "tests/components/summary/verify_http.py").read_text(
            encoding="utf-8"
        )
        metric_http = (ROOT / "tests/components/metrics/verify_http.py").read_text(
            encoding="utf-8"
        )
        comparison_http = (
            ROOT / "tests/components/comparison/verify_http.py"
        ).read_text(encoding="utf-8")
        compose(
            "exec",
            "-T",
            "api",
            "python",
            "-",
            input_text=f"""
identity = {{"__name__": "identity_http"}}
exec(compile({http_checks!r}, "identity_http.py", "exec"), identity)
sessions = {{"__name__": "sessions_http"}}
exec(compile({session_http!r}, "sessions_http.py", "exec"), sessions)
holds = {{"__name__": "hold_http"}}
exec(compile({hold_http!r}, "hold_http.py", "exec"), holds)
stock = {{"__name__": "stock_http"}}
exec(compile({stock_http!r}, "stock_http.py", "exec"), stock)
claims = {{"__name__": "claim_http"}}
exec(compile({claim_http!r}, "claim_http.py", "exec"), claims)
shifts = {{"__name__": "shift_http"}}
exec(compile({shift_http!r}, "shift_http.py", "exec"), shifts)
replay = {{"__name__": "replay_http"}}
exec(compile({replay_http!r}, "replay_http.py", "exec"), replay)
decisions = {{"__name__": "decision_http"}}
exec(compile({decision_http!r}, "decision_http.py", "exec"), decisions)
issue = {{"__name__": "issue_http"}}
exec(compile({issue_http!r}, "issue_http.py", "exec"), issue)
counts = {{"__name__": "counts_http"}}
exec(compile({count_http!r}, "counts_http.py", "exec"), counts)
summary = {{"__name__": "summary_http"}}
exec(compile({summary_http!r}, "summary_http.py", "exec"), summary)
metrics = {{"__name__": "metric_http"}}
exec(compile({metric_http!r}, "metric_http.py", "exec"), metrics)
comparison = {{"__name__": "comparison_http"}}
exec(compile({comparison_http!r}, "comparison_http.py", "exec"), comparison)
expenses = {{"__name__": "expense_http"}}
exec(compile({expense_http!r}, "expense_http.py", "exec"), expenses)
followup = {{"__name__": "followup_http"}}
exec(compile({followup_http!r}, "followup_http.py", "exec"), followup)
digests = {{"__name__": "digest_http"}}
exec(compile({digest_http!r}, "digest_http.py", "exec"), digests)
reads = {{"__name__": "read_http"}}
exec(compile({read_http!r}, "read_http.py", "exec"), reads)
sessions["main"](identity["login"], "scope_roster", holds["exercise"], stock["exercise"], claims["exercise"], shifts["exercise"], replay["exercise"], decisions["exercise"], issue["exercise"], counts["exercise"], comparison["exercise"], expenses["exercise"], managed=(metrics["exercise"], summary["exercise"], followup["exercise"], digests["exercise"], reads["exercise"]))
""",
        )
        # Work one whole shift on a database that no other proof has touched.
        journey = (("identity", "identity/verify_http"), ("sessions", "sessions/verify_http"),
                   ("seed", "journey/seed"), ("totals", "journey/totals"),
                   ("journey", "journey/verify_http"))  # fmt: skip
        script = ""
        for name, file in journey:
            code = (ROOT / f"tests/components/{file}.py").read_text(encoding="utf-8")
            script += f'{name} = {{"__name__": "{name}_shift"}}\n'
            script += f'exec(compile({code!r}, "{name}.py", "exec"), {name})\n'
        script += """journey["main"](
            identity["login"], sessions["serve"], seed, totals["verify"])"""
        compose("exec", "-T", "api", "python", "-", input_text=script)
        script = ""
        for name, code in (
            ("identity", http_checks),
            ("seeds", identity),
            (
                "grants",
                (ROOT / "tests/components/grants/verify_http.py").read_text(
                    encoding="utf-8"
                ),
            ),
            (
                "journey",
                (ROOT / "tests/components/journey/seed.py").read_text(encoding="utf-8"),
            ),
            (
                "races",
                (ROOT / "tests/components/races/verify_http.py").read_text(
                    encoding="utf-8"
                ),
            ),
            (
                "expenses",
                (
                    ROOT / "tests/components/expense-integration/verify_http.py"
                ).read_text(encoding="utf-8"),
            ),
        ):
            script += f'{name} = {{"__name__": "{name}_grants"}}\n'
            script += f'exec(compile({code!r}, "{name}.py", "exec"), {name})\n'
        script += (
            "def more(*services):\n"
            '    races["main"](grants, identity, seeds, journey, *services)\n'
            '    expenses["main"](grants, identity, seeds, *services)\n'
            'grants["main"](identity, seeds, more)'
        )
        compose("exec", "-T", "api", "python", "-", input_text=script)
        for _ in range(2):
            # Seeding must not recreate the healthy API or change its published port.
            compose("run", "--no-deps", "--build", "--rm", "seed")
            verification = (ROOT / "tests/environment/verify_seed.py").read_text(
                encoding="utf-8"
            )
            compose("exec", "-T", "api", "python", "-", input_text=verification)
        compose("stop", "openfga")
        wait_for_readiness(api, 503)
        compose(
            "exec",
            "-T",
            "worker",
            "python",
            "-",
            input_text="""import json
from urllib.error import HTTPError
from urllib.request import urlopen

with urlopen("http://127.0.0.1:8001/health", timeout=8) as response:
    assert json.load(response) == {"status": "ok"}
try:
    urlopen("http://127.0.0.1:8001/ready", timeout=8).close()
except HTTPError as error:
    assert error.code == 503
    assert json.load(error)["dependencies"] == {
        "database": True, "oidc": True, "openfga": False
    }
else:
    raise AssertionError("worker readiness did not degrade")
""",
        )
        compose(
            "exec",
            "-T",
            "api",
            "python",
            "-",
            input_text="""from uuid import UUID

from app.identity.access import Binding, PolicyUnavailable
from app.identity.relationships import RelationshipPolicy, Relationships
from app.identity.scope import Scope

policy = RelationshipPolicy(
    Relationships(url="http://openfga:8080", store="S", model="M")
)
scope = Scope(*(UUID(int=i) for i in range(1, 6)))
try:
    policy.allows(Binding(subject="s", role="capture", scope=scope), "site.read")
except PolicyUnavailable:
    pass
else:
    raise AssertionError("A stopped relationship service allowed access")
""",
        )
        compose("start", "openfga")
        wait_for_readiness(api, 200)
        compose("exec", "-T", "api", "python", "-", input_text=verification)
        print("Verified dependency outage and recovery for the Compose stack.")
        # Last, because it stops this stack. Every earlier proof left its rows here.
        from tools.ci.services import recovery

        recovery.verify(project, "scope_roster")
    finally:
        compose(
            "--profile",
            "fixtures",
            "down",
            "--volumes",
            "--remove-orphans",
            "--rmi",
            "local",
        )


if __name__ == "__main__":
    # The device drill has its own database and mostly waits for a lease to end.
    drill = subprocess.Popen((sys.executable, "-m", "tools.ci.services.device"))
    try:
        main()
    finally:
        failed = drill.wait() != 0
    if failed:
        raise SystemExit("The device drill failed")
