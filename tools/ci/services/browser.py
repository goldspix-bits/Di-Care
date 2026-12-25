"""Run the synthetic identity journey in a disposable Compose namespace."""

import json
import os
import secrets
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from tools.ci.services.witness import checklist

ROOT = Path(__file__).resolve().parents[3]


# Serve the synthetic shift from a new database, which only this process prepares.
SERVER = '''
source = make_url(os.environ["DATABASE_URL"])
assert source.host == "postgres" and source.database == "di_care"
with create_engine(source, isolation_level="AUTOCOMMIT").connect() as conn:
    conn.exec_driver_sql("CREATE DATABASE browser_journey")
url = source.set(database="browser_journey")
os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
from alembic import command
from alembic.config import Config
command.upgrade(Config("alembic.ini"), "head")
password = secrets.token_hex(24)
admin = create_engine(url)
day = shift["seed"](admin, "browser_app", "browser_store", password)
# The meter and the approved policy of the loop. The site's owner enters both.
METER = "00000000-0000-0000-0000-000000000990"
with admin.begin() as conn:
    owner = (shift["A"], shift["SITE"], shift["X"])
    conn.exec_driver_sql(
        """INSERT INTO asset_meter VALUES (%s,%s,%s,DEFAULT,%s,%s,'loop',%s,'tds','ppm',1,
           false)""", (*owner, METER, shift["LOOP"], shift["LOOP"]))
    conn.exec_driver_sql("INSERT INTO loop_policy VALUES (%s,%s,%s,DEFAULT,%s,%s,1,60)",
                         (*owner, shift["POLICY"], shift["LOOP"]))
    conn.exec_driver_sql(
        "INSERT INTO loop_check VALUES (%s,%s,%s,DEFAULT,%s,1,'tds','ppm',50,30)",
        (*owner, shift["LOOP"]))
bindings = [
    dict(subject=person, role="capture",
         scope={**selection, "principal_id": person, "assignment_id": grant})
    for selection, person, grant in (
        (PRIMARY, AVERY, GRANT), (SITE_ONLY, AVERY, SITE_GRANT), (SECOND, BLAIR, GRANT))
]
bindings.append(dict(subject=BLAIR, role="billing",
    scope={**PRIMARY, "principal_id": BLAIR, "assignment_id": str(shift["COVER"])}))
stock = goods["StockDrill"](admin, "browser_app", "browser_store", password, shift, day)
runtime = create_engine(url.set(username="browser_app", password=password))
follow = missed["FollowDrill"](admin, "browser_app", shift, day)
weekly = report["DigestDrill"](admin, runtime, "browser_app", "browser_store", password, shift)
tablets = offline["OfflineDrill"](admin, runtime, "browser_app", "browser_store", password, shift, day)
receiving = arrivals["ReceivingDrill"](admin, "browser_app", shift)
loops = water["WaterDrill"](admin, runtime, "browser_app", shift, day)
audits = lookup["AuditDrill"](admin, "browser_app", shift)
above = heads["NetworkDrill"](admin, "browser_app", shift)
opening = first["OpeningDrill"](admin, "browser_app", shift)
moves = parcels["MovesDrill"](admin, "browser_app", shift)
money = ledgers["MoneyDrill"](admin, "browser_app", shift)
pictures = snaps["PhotosDrill"](admin, shift, day)
again = second["ReuseDrill"](admin, runtime, "browser_app", "browser_store", password, shift, day, ISSUER)
staff = joiners["PeopleDrill"](admin, runtime, "browser_app", shift, ISSUER)
centres = setup["PlaceDrill"](admin, runtime, "browser_app", ISSUER, joiners["HELPER"])
bindings += loops.bindings() + money.bindings() + pictures.bindings() + moves.bindings() + again.bindings() + opening.bindings() + audits.bindings() + above.bindings() + receiving.bindings() + stock.bindings() + follow.bindings() + weekly.bindings() + tablets.bindings()
billing = [dict(booked_service="HD", payer="PAYER", ownership=ownership,
                setting="centre", contract="SYN-26", package="HD",
                service="HD-" + ownership, invoice_due_days=7)
           for ownership in ("FIRST", "REPEAT", "BYO")]
Path("/tmp/browser-identity.json").write_text(json.dumps(dict(
    origin=ORIGIN, issuer=ISSUER, client_id="di-care-local", local_demo=True,
    bindings=bindings, billing=billing, step_up=dict(acr="mfa"),
    expenses=dict(limit_minor=500000, currency="INR"), scheme=money.scheme(),
    assist="stand_in", cameras=pictures.cameras())))
os.environ["DI_CARE_IDENTITY_CONFIG"] = "/tmp/browser-identity.json"
os.environ["IDENTITY_DATABASE_URL"] = url.set(
    username="browser_app", password=password).render_as_string(hide_password=False)
release = drill["Drill"](admin, runtime, "browser_app", shift, day, METER)
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

class Control(BaseHTTPRequestHandler):
    """What the screens cannot do: change the loop, and read the final rows."""
    def reply(self, status, body):
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body.encode())
    def do_GET(self):
        self.reply(200, json.dumps(dict(day=str(day), roster=shift["roster"](day).decode(), meter=METER)))
    def do_POST(self):
        try:
            if self.path in ("/verify", "/verify-billing"):
                check = "verify_care" if self.path == "/verify" else "verify_correction"
                totals[check](admin, day)
                self.reply(200, "Database totals match")
                return
            if self.path in ("/digest/prepare", "/digest/end_role"):
                step = self.path.removeprefix("/digest/")
                self.reply(200, json.dumps(getattr(weekly, step)()))
                return
            if self.path in ("/offline/prepare", "/offline/verify"):
                step = self.path.removeprefix("/offline/")
                self.reply(200, json.dumps(getattr(tablets, step)()))
                return
            if self.path in ("/follow/prepare", "/follow/verify"):
                step = self.path.removeprefix("/follow/")
                self.reply(200, json.dumps(getattr(follow, step)()))
                return
            if self.path in ("/water/prepare", "/water/start", "/water/verify"):
                step = self.path.removeprefix("/water/")
                self.reply(200, json.dumps(getattr(loops, step)()))
                return
            if self.path == "/network/prepare":
                self.reply(200, json.dumps(above.prepare()))
                return
            if self.path in ("/audit/prepare", "/audit/verify"):
                step = self.path.removeprefix("/audit/")
                self.reply(200, json.dumps(getattr(audits, step)()))
                return
            if self.path in ("/money/prepare", "/money/verify"):
                step = self.path.removeprefix("/money/")
                self.reply(200, json.dumps(getattr(money, step)()))
                return
            if self.path in ("/photos/prepare", "/photos/start", "/photos/verify"):
                step = self.path.removeprefix("/photos/")
                self.reply(200, json.dumps(getattr(pictures, step)()))
                return
            if self.path in ("/moves/prepare", "/moves/verify", "/moves/devices"):
                step = self.path.removeprefix("/moves/")
                self.reply(200, json.dumps(getattr(moves, step)()))
                return
            if self.path in ("/opening/prepare", "/opening/verify"):
                step = self.path.removeprefix("/opening/")
                self.reply(200, json.dumps(getattr(opening, step)()))
                return
            if self.path in ("/reuse/prepare", "/reuse/treat", "/reuse/verify"):
                step = self.path.removeprefix("/reuse/")
                self.reply(200, json.dumps(getattr(again, step)()))
                return
            if self.path in ("/places/prepare", "/places/verify"):
                step = self.path.removeprefix("/places/")
                self.reply(200, json.dumps(getattr(centres, step)()))
                return
            if self.path in ("/people/prepare", "/people/verify"):
                step = self.path.removeprefix("/people/")
                found = getattr(staff, step)()
                if step == "prepare":
                    # From now on, the same server reads who may work from the database.
                    settings = Settings(origin=ORIGIN, issuer=ISSUER, client_id="di-care-local",
                                        local_demo=True, assignments="database",
                                        step_up=dict(acr="mfa"))
                    app.router.routes[-1].app = create_identity_app(settings, runtime)
                self.reply(200, json.dumps(found))
                return
            if self.path in ("/receiving/prepare", "/receiving/verify"):
                step = self.path.removeprefix("/receiving/")
                self.reply(200, json.dumps(getattr(receiving, step)()))
                return
            if self.path in ("/stock/prepare", "/stock/verify"):
                step = self.path.removeprefix("/stock/")
                self.reply(200, json.dumps(getattr(stock, step)()))
                return
            if self.path.startswith("/drill/"):
                step = self.path.removeprefix("/drill/")
                assert step in ("prepare", "high_reading", "release", "silence_writer",
                                "evidence")
                self.reply(200, json.dumps(getattr(release, step)()))
                return
            status = self.path.removeprefix("/loop/")
            assert status in ("held", "released")
            with admin.begin() as conn:
                changed = conn.exec_driver_sql(
                    "UPDATE centre_loop SET version=version+1, status=%s,"
                    " confirmed_version=version+1, confirmed_at=now()", (status,))
                assert changed.rowcount == 1
            self.reply(200, status)
        except Exception as error:
            self.reply(500, repr(error))

Thread(target=HTTPServer(("127.0.0.1", 8767), Control).serve_forever, daemon=True).start()
from app.identity.oidc import Settings
from app.identity.routes import create_identity_app
from app.main import app
uvicorn.run(app, host="127.0.0.1", port=8766, access_log=False)
'''


def main() -> None:
    project = "di-care-browser-" + secrets.token_hex(6)
    env = {**os.environ, "DI_CARE_API_PORT": "0", "DI_CARE_OIDC_PORT": "0"}
    compose = ["docker", "compose", "--env-file", ".env.example", "-p", project]

    def run(
        *args: str, input: str | None = None, capture_output: bool = False
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            args,
            cwd=ROOT,
            env=env,
            check=True,
            text=True,
            input=input,
            capture_output=capture_output,
        )

    web_container = project + "-web"
    try:
        run("docker", "build", "-f", "web/Dockerfile", "-t", project, ".")
        run("npm.cmd" if os.name == "nt" else "npm", "run", "build", "--prefix", "web")
        run(*compose, "up", "--build", "--wait", "--wait-timeout", "180")
        api = run(*compose, "ps", "-q", "api", capture_output=True).stdout.strip()
        assert api
        source = (ROOT / "tests/components/identity/verify_http.py").read_text(
            encoding="utf-8"
        )
        source = source[: source.index("def main() -> None:")]
        seed = (ROOT / "tests/components/journey/seed.py").read_text(encoding="utf-8")
        drill = (ROOT / "tests/components/release-drill/drill.py").read_text(
            encoding="utf-8"
        )
        missed = (ROOT / "tests/components/followup-ui/follow_drill.py").read_text(
            encoding="utf-8"
        )
        report = (ROOT / "tests/components/digest-ui/digest_drill.py").read_text(
            encoding="utf-8"
        )
        offline = (ROOT / "tests/components/tablet-ui/offline_drill.py").read_text(
            encoding="utf-8"
        )
        goods = (ROOT / "tests/components/variance-ui/stock_drill.py").read_text(
            encoding="utf-8"
        )
        water = (ROOT / "tests/components/release-drill/water_drill.py").read_text(
            encoding="utf-8"
        )
        lookup = (ROOT / "tests/components/audit-ui/audit_drill.py").read_text(
            encoding="utf-8"
        )
        heads = (ROOT / "tests/components/network-ui/network_drill.py").read_text(
            encoding="utf-8"
        )
        arrivals = (
            ROOT / "tests/components/receiving-ui/receiving_drill.py"
        ).read_text(encoding="utf-8")
        first = (ROOT / "tests/components/opening-ui/opening_drill.py").read_text(
            encoding="utf-8"
        )
        parcels = (ROOT / "tests/components/moves-ui/moves_drill.py").read_text(
            encoding="utf-8"
        )
        ledgers = (ROOT / "tests/components/money-ui/money_drill.py").read_text(
            encoding="utf-8"
        )
        snaps = (ROOT / "tests/components/photos-ui/photos_drill.py").read_text(
            encoding="utf-8"
        )
        second = (ROOT / "tests/components/reuse-ui/reuse_drill.py").read_text(
            encoding="utf-8"
        )
        joiners = (ROOT / "tests/components/people-ui/people_drill.py").read_text(
            encoding="utf-8"
        )
        setup = (ROOT / "tests/components/places-ui/place_drill.py").read_text(
            encoding="utf-8"
        )
        totals = (ROOT / "tests/components/journey/totals.py").read_text(
            encoding="utf-8"
        )
        for name, code in (
            ("shift", seed),
            ("totals", totals),
            ("drill", drill),
            ("goods", goods),
            ("arrivals", arrivals),
            ("lookup", lookup),
            ("heads", heads),
            ("joiners", joiners),
            ("setup", setup),
            ("water", water),
            ("missed", missed),
            ("report", report),
            ("offline", offline),
            ("first", first),
            ("parcels", parcels),
            ("ledgers", ledgers),
            ("snaps", snaps),
            ("second", second),
        ):
            source += f'{name} = {{"__name__": "{name}"}}\n'
            source += f'exec(compile({code!r}, "{name}.py", "exec"), {name})\n'
        source += SERVER
        with tempfile.TemporaryDirectory(prefix="di-browser-") as folder:
            script = Path(folder) / "server.py"
            script.write_text(source, encoding="utf-8")
            run("docker", "cp", str(script), api + ":/tmp/browser-server.py")
            run(
                "docker",
                "exec",
                "-d",
                api,
                "sh",
                "-c",
                "python -c \"import sys,runpy; sys.path.insert(0, '/srv/di-care'); runpy.run_path('/tmp/browser-server.py')\" > /tmp/browser-server.log 2>&1",
            )
            run(
                "docker",
                "run",
                "-d",
                "--name",
                web_container,
                "--network",
                "container:" + api,
                "-e",
                "API_UPSTREAM=http://127.0.0.1:8766",
                "-e",
                "DI_CARE_SYNTHETIC=1",
                project,
            )
            for attempt in range(60):
                probe = subprocess.run(
                    [
                        "docker",
                        "exec",
                        api,
                        "python",
                        "-c",
                        "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/', timeout=2)",
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if probe.returncode == 0:
                    break
                time.sleep(1)
            else:
                run("docker", "exec", api, "cat", "/tmp/browser-server.log")
                raise RuntimeError("Synthetic browser server did not become ready")
            for name in (
                "browser-test.mjs",
                "browser-open.mjs",
                "browser-shift.mjs",
                "browser-release.mjs",
                "browser-stock.mjs",
                "browser-receiving.mjs",
                "browser-audit.mjs",
                "browser-network.mjs",
                "browser-opening.mjs",
                "browser-moves.mjs",
                "browser-devices.mjs",
                "browser-money.mjs",
                "browser-photos.mjs",
                "browser-reuse.mjs",
                "browser-follow.mjs",
                "browser-digest.mjs",
                "browser-offline.mjs",
                "browser-unlock.mjs",
                "browser-outage.mjs",
                "browser-people.mjs",
                "browser-places.mjs",
                "browser-water.mjs",
                "browser-factor.mjs",
            ):
                shutil.copy(ROOT / "tools/ci" / name, Path(folder) / name)
            shutil.copytree(
                ROOT / "web/node_modules/playwright",
                Path(folder) / "node_modules/playwright",
            )
            shutil.copytree(
                ROOT / "web/node_modules/playwright-core",
                Path(folder) / "node_modules/playwright-core",
            )
            try:
                run(
                    "docker",
                    "run",
                    "--rm",
                    "--network",
                    "container:" + api,
                    "-v",
                    str(folder) + ":/browser",
                    "-w",
                    "/browser",
                    "mcr.microsoft.com/playwright:v1.57.0-noble",
                    "sh",
                    "-c",
                    "node browser-test.mjs && node browser-shift.mjs && node browser-release.mjs && node browser-stock.mjs && node browser-receiving.mjs && node browser-audit.mjs && node browser-network.mjs && node browser-opening.mjs && node browser-moves.mjs && node browser-devices.mjs && node browser-money.mjs && node browser-photos.mjs && node browser-reuse.mjs && node browser-follow.mjs && node browser-digest.mjs && node browser-offline.mjs && node browser-unlock.mjs && node browser-outage.mjs && node browser-water.mjs && node browser-people.mjs && node browser-places.mjs",
                )
            except subprocess.CalledProcessError:
                # The reason is often on the server's side.
                run("docker", "exec", api, "tail", "-60", "/tmp/browser-server.log")
                raise
            revision = run("git", "rev-parse", "HEAD", capture_output=True).stdout
            evidence = json.loads(
                (Path(folder) / "release-evidence.json").read_text(encoding="utf-8")
            )
            signed_later = checklist(evidence, revision.strip())
            if screenshot := os.getenv("DI_CARE_BROWSER_SCREENSHOT"):
                Path(screenshot).with_name("release-witness.md").write_text(
                    signed_later, encoding="utf-8"
                )
                shutil.copy(Path(folder) / "shell-workspace.png", screenshot)
                for name in (
                    "shift-scan.png",
                    "shift-roster.png",
                    "shift-billing.png",
                    "shift-centre.png",
                    "stock.png",
                    "deliveries.png",
                    "audit.png",
                    "network.png",
                    "monthly.png",
                    "ceo.png",
                    "dialyzers.png",
                    "people.png",
                    "setup.png",
                    "follow-up.png",
                    "moved.png",
                    "report-tablet.png",
                    "report-desktop.png",
                    "shift-offline.png",
                    "shift-outage.png",
                    "tablets.png",
                    "opening.png",
                    "replaced.png",
                    "label.png",
                    "moves.png",
                    "devices.png",
                    "rates.png",
                    "expenses.png",
                    "exercises.png",
                    "scheme.png",
                    "photos.png",
                    "phones.png",
                    "briefing.png",
                    "questions.png",
                    "camera.png",
                    "walk-ins.png",
                    "unlock.png",
                    "outage.png",
                    "paper.png",
                    "water-hold.png",
                    "water-release.png",
                ):
                    shutil.copy(Path(folder) / name, Path(screenshot).with_name(name))
    finally:
        subprocess.run(
            ["docker", "rm", "-f", web_container],
            cwd=ROOT,
            check=False,
            capture_output=True,
        )
        subprocess.run(
            ["docker", "image", "rm", project],
            cwd=ROOT,
            check=False,
            capture_output=True,
        )
        subprocess.run(
            [*compose, "down", "--volumes", "--remove-orphans"],
            cwd=ROOT,
            env=env,
            check=False,
        )


if __name__ == "__main__":
    main()
