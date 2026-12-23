"""Run the synthetic identity journey in a disposable Compose namespace."""

import os
import secrets
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


# The runtime login's grants, as listed in the sessions, stock issue, counts, comparison and metrics READMEs.
RUNTIME_GRANTS = """
    GRANT SELECT, INSERT ON external_booking, care_session, session_event,
        service_disposition, command_receipt TO scope_reader;
    GRANT INSERT ON event_audit, event_outbox TO scope_reader;
    GRANT UPDATE (state, version, station_id, loop_version) ON care_session TO scope_reader;
    GRANT SELECT, UPDATE (operator_id) ON centre_loop, centre_station TO scope_reader;
    GRANT SELECT ON stock_lot, stock_item, kit_recipe, recipe_component,
        service_rate TO scope_reader;
    GRANT SELECT, INSERT ON serial_use, actual_component, stock_movement TO scope_reader;
    GRANT SELECT, UPDATE (state, version) ON serial_unit TO scope_reader;
    GRANT SELECT, INSERT ON count_snapshot, snapshot_movement, count_line, variance_case,
        variance_reason, invoice_fact, comparison_case,
        metric_run, metric_member, metric_value TO scope_reader;
"""
# One synthetic station with a current release in every active scope.
RELEASED_STATION = """
    INSERT INTO centre_loop (operator_id, site_id, entity_id, loop_id, version, status,
        policy_id, released_at, release_until, confirmed_version, confirmed_at, confirmed_until)
    SELECT DISTINCT operator_id, site_id, entity_id,
        '00000000-0000-0000-0000-000000000386'::uuid, 1, 'released',
        '00000000-0000-0000-0000-000000000387'::uuid, now(), now() + interval '1 hour',
        1, now(), now() + interval '1 hour'
    FROM assignment;
    INSERT INTO centre_station (operator_id, site_id, entity_id, station_id, loop_id)
    SELECT operator_id, site_id, entity_id,
        '00000000-0000-0000-0000-000000000385'::uuid, loop_id
    FROM centre_loop;
"""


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
        identity = (ROOT / "tools/ci/services/identity.py").read_text(encoding="utf-8")
        run(*compose, "exec", "-T", "api", "python", "-", "upgrade", input=identity)
        api = run(*compose, "ps", "-q", "api", capture_output=True).stdout.strip()
        assert api
        source = (ROOT / "tests/components/identity/verify_http.py").read_text(
            encoding="utf-8"
        )
        source = source[: source.index("def main() -> None:")]
        source += (
            """\nsource = make_url(os.environ["DATABASE_URL"])\nurl = source.set(database="scope_upgrade")\nos.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)\nfrom alembic import command\nfrom alembic.config import Config\ncommand.upgrade(Config("alembic.ini"), "0013")\nadmin = create_engine(url)\npassword = secrets.token_hex(24)\nwith admin.begin() as conn:\n    conn.exec_driver_sql("""
            + repr(RUNTIME_GRANTS)
            + """)\n    conn.exec_driver_sql("""
            + repr(RELEASED_STATION)
            + """)\n    conn.exec_driver_sql("UPDATE principal SET issuer=%s", (ISSUER,))\n    conn.exec_driver_sql(f"CREATE ROLE scope_http LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '{password}' IN ROLE scope_reader")\nbindings = [dict(subject=person, role="capture", scope={**selection, "principal_id": person, "assignment_id": grant}) for selection, person, grant in ((PRIMARY, AVERY, GRANT), (SITE_ONLY, AVERY, SITE_GRANT), (SECOND, BLAIR, GRANT))]\nPath("/tmp/browser-identity.json").write_text(json.dumps(dict(origin=ORIGIN, issuer=ISSUER, client_id="di-care-local", local_demo=True, bindings=bindings)))\nos.environ["DI_CARE_IDENTITY_CONFIG"] = "/tmp/browser-identity.json"\nos.environ["IDENTITY_DATABASE_URL"] = url.set(username="scope_http", password=password).render_as_string(hide_password=False)\nfrom app.main import app\nuvicorn.run(app, host="127.0.0.1", port=8766, access_log=False)\n"""
        )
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
            shutil.copy(
                ROOT / "tools/ci/browser-test.mjs", Path(folder) / "browser-test.mjs"
            )
            shutil.copytree(
                ROOT / "web/node_modules/playwright",
                Path(folder) / "node_modules/playwright",
            )
            shutil.copytree(
                ROOT / "web/node_modules/playwright-core",
                Path(folder) / "node_modules/playwright-core",
            )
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
                "node",
                "/browser/browser-test.mjs",
            )
            if screenshot := os.getenv("DI_CARE_BROWSER_SCREENSHOT"):
                shutil.copy(Path(folder) / "shell-workspace.png", screenshot)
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
