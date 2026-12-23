"""Run the synthetic identity journey in a disposable Compose namespace."""

import os
import secrets
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


# Serve the synthetic shift from a new database, which only this process prepares.
SERVER = """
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
shift["seed"](create_engine(url), "browser_app", "browser_store", password)
bindings = [
    dict(subject=person, role="capture",
         scope={**selection, "principal_id": person, "assignment_id": grant})
    for selection, person, grant in (
        (PRIMARY, AVERY, GRANT), (SITE_ONLY, AVERY, SITE_GRANT), (SECOND, BLAIR, GRANT))
]
Path("/tmp/browser-identity.json").write_text(json.dumps(dict(
    origin=ORIGIN, issuer=ISSUER, client_id="di-care-local", local_demo=True,
    bindings=bindings)))
os.environ["DI_CARE_IDENTITY_CONFIG"] = "/tmp/browser-identity.json"
os.environ["IDENTITY_DATABASE_URL"] = url.set(
    username="browser_app", password=password).render_as_string(hide_password=False)
from app.main import app
uvicorn.run(app, host="127.0.0.1", port=8766, access_log=False)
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
        api = run(*compose, "ps", "-q", "api", capture_output=True).stdout.strip()
        assert api
        source = (ROOT / "tests/components/identity/verify_http.py").read_text(
            encoding="utf-8"
        )
        source = source[: source.index("def main() -> None:")]
        seed = (ROOT / "tests/components/journey/seed.py").read_text(encoding="utf-8")
        source += 'shift = {"__name__": "shift_seed"}\n'
        source += f'exec(compile({seed!r}, "seed.py", "exec"), shift)\n' + SERVER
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
