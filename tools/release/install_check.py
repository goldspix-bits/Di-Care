"""Install a release as a stranger would, work a practice shift, and recover it.

python -m tools.release.install_check --from REF [--to REF] --work NEW_FOLDER

It uses only what a release contains, on this computer, with made-up people. With
--to, it upgrades before the backup. It leaves nothing running, unless --keep is given.
"""

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
from collections.abc import Sequence
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
CARE, LOGIN = "care.test", "login.care.test"
PEOPLE = {
    "admin.one": ("Asha Demo", None),
    "admin.two": ("Bela Demo", None),
    "nurse": ("Nila Demo", "capture"),
    "technician": ("Tara Demo", "technician"),
    "water": ("Wren Demo", "release"),
    "warehouse": ("Hari Demo", "warehouse"),
    "manager": ("Mina Demo", "manager"),
}


def say(line: str) -> None:
    print(f"{datetime.now(UTC):%H:%M:%S} {line}", flush=True)


def run(command: Sequence[str], folder: Path, **more: Any) -> str:
    done = subprocess.run(
        command, cwd=folder, capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "MSYS_NO_PATHCONV": "1"}, **more,
    )  # fmt: skip
    if done.returncode:
        sys.exit(
            f"{' '.join(command[:9])}\n{done.stdout[-2000:]}\n{done.stderr[-4000:]}"
        )
    told: str = done.stdout
    return told


def unpack(ref: str, folder: Path) -> Path:
    """The files of a release, without its history."""
    data = subprocess.run(
        ["git", "archive", "--format=tar", ref],
        cwd=ROOT,
        check=True,
        capture_output=True,
    ).stdout
    with tarfile.open(fileobj=BytesIO(data)) as files:
        files.extractall(folder, filter="data")
    return folder / "deploy" / "install"


class Installation:
    def __init__(self, folder: Path, project: str) -> None:
        self.folder, self.project = folder, project

    def compose(self, *command: str) -> str:
        return run(["docker", "compose", "-p", self.project, *command], self.folder)

    def up(self, *services: str) -> None:
        self.compose(
            "up", "-d", "--build", "--wait", "--wait-timeout", "600", *services
        )

    def setup(self, *command: str) -> str:
        return self.compose("run", "--rm", "setup", *command)

    def recovery(self, *command: str) -> None:
        run(
            [sys.executable, "-m", "tools.recovery", command[0], "--project", self.project,
             "--installation", str(self.folder), *command[1:]],
            ROOT,
        )  # fmt: skip

    def remove(self) -> None:
        self.compose("--profile", "setup", "down", "--volumes")


def first_settings(folder: Path) -> None:
    run(["sh", "secrets.sh", CARE, LOGIN], folder)
    with (folder / ".env").open("a", encoding="utf-8", newline="\n") as file:
        file.write("CARE_ADDRESS=127.0.0.1\n")


def practise(part: str, state: Path) -> None:
    say(run(["node", "tools/release/mock-shift.mjs", part, str(state)], ROOT).strip())


def main() -> None:
    parser = argparse.ArgumentParser(prog="tools.release.install_check")
    parser.add_argument("--from", dest="start", required=True)
    parser.add_argument("--to")
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--keep", action="store_true")
    given = parser.parse_args()
    work = given.work.resolve()
    work.mkdir(parents=True)
    name = f"di-care-check-{secrets.token_hex(4)}"
    here = Installation(unpack(given.start, work / "one"), name)
    there: Installation | None = None
    done = False
    try:
        first_settings(here.folder)
        here.up("postgres", "oidc", "proxy")
        accounts = {}
        for login, (person, role) in PEOPLE.items():
            told = here.setup("account", login, *person.split())
            number, password, secret = (
                re.search(pattern, told)[1]  # type: ignore[index]
                for pattern in (r"ID: (\S+)", r"sign-in: (\S+)", r"app: (\S+)")
            )
            accounts[login] = dict(
                id=number, name=person, role=role, password=password, secret=secret
            )
        centre = json.loads(
            (here.folder / "centre.example.json").read_text(encoding="utf-8")
        )
        file = here.folder / "config" / "centre.json"
        file.write_text(json.dumps(centre), encoding="utf-8")
        here.setup("first", "/config/centre.json", "--admin", "admin.one",
                   "--admin", "admin.two")  # fmt: skip
        here.up()
        say(f"{given.start} is installed.")
        state = work / "state.json"
        state.write_text(
            json.dumps(
                dict(
                    care=CARE, login=LOGIN, site=centre["site_code"], accounts=accounts
                )
            ),
            encoding="utf-8",
        )
        practise("people", state)
        practise("stock", state)
        centre["kits"] = [{"code": "PRACTICE", "items": {"TUBING": 1}}]
        file.write_text(json.dumps(centre), encoding="utf-8")
        say(here.setup("equip", "/config/centre.json").strip())
        practise("shift", state)
        practise("look", state)
        if given.to:
            # New files beside the old settings, as the guide says.
            newer = unpack(given.to, work / "two")
            for kept in (".env", "config", "certs"):
                source = here.folder / kept
                copy = shutil.copytree if source.is_dir() else shutil.copyfile
                copy(source, newer / kept)
            run(["sh", "upgrade.sh"], newer)
            here = Installation(newer, name)
            here.up()
            say(f"Upgraded to {given.to}.")
            practise("look", state)
            practise("weekly", state)
        # Back up, and bring it back on an empty host with new passwords.
        others = [
            s for s in here.compose("ps", "--services").split() if s != "postgres"
        ]
        here.compose("stop", *others)
        key, saved = work / "backup.key", work / "di-care.dcb"
        key.write_text(secrets.token_hex(32), encoding="ascii")
        patients = work / "patient-keys.json"
        here.compose("cp", "api:/keys/patient-keys.json", str(patients))
        here.recovery("backup", "--key-file", str(key), "--file", str(saved),
                      "--config", str(here.folder / "config" / "care.json"))  # fmt: skip
        here.compose("stop", "postgres")
        there = Installation(
            unpack(given.to or given.start, work / "three"), name + "-restored"
        )
        first_settings(there.folder)
        carry_sign_in(here.folder, there.folder)
        env = there.folder / ".env"
        usual = env.read_text(encoding="utf-8")
        env.write_text(usual + "DI_CARE_EMPTY=1\n", encoding="utf-8", newline="\n")
        there.up("postgres")
        there.recovery("restore", "--key-file", str(key), "--file", str(saved),
                       "--output", str(work / "restored"))  # fmt: skip
        env.write_text(usual, encoding="utf-8", newline="\n")
        report = json.loads((work / "restored" / "report.json").read_text())
        if not report["matches"]:
            sys.exit(f"The restored data differs: {report['differences']}")
        shutil.copyfile(work / "restored" / "care.json",
                        there.folder / "config" / "care.json")  # fmt: skip
        there.compose("run", "--rm", "--no-deps", "-T", "-v", f"{patients}:/from.json:ro",
                      "--entrypoint", "sh", "setup", "-c",
                      "cp /from.json /keys/patient-keys.json && "
                      "chown 10001:10001 /keys/patient-keys.json && "
                      "chmod 600 /keys/patient-keys.json")  # fmt: skip
        there.up()
        practise("look", state)
        if given.to:
            practise("weekly", state)
        say(f"Every row and rule matches: {json.dumps(report['totals'])[:300]}")
        done = True
    finally:
        if not given.keep:
            for one in filter(None, (here, there)):
                one.remove()
    if done:
        say("Installed, practised, backed up and restored from published files only.")


def carry_sign_in(old: Path, new: Path) -> None:
    """The restored sign-in service still knows its earlier administrator."""
    line = re.compile(r"^SIGN_IN_PASSWORD=.*$", re.MULTILINE)
    found = line.search((old / ".env").read_text(encoding="utf-8"))
    assert found
    env = new / ".env"
    env.write_text(
        line.sub(found[0], env.read_text(encoding="utf-8")),
        encoding="utf-8",
        newline="\n",
    )


if __name__ == "__main__":
    main()
