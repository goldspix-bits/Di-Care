"""Rehearse one clean revision, and open a locked evaluation once. See README.md."""

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

from tools.rehearsal.checklist import checklist
from tools.rehearsal.evidence import SUITES, Ran, judge, overall, suites, validate

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = ROOT / "tests/system/scenarios.json"
OPEN_SPLITS = ("train", "validation")
INPUTS = ("bookings.jsonl", "rates.jsonl", "stock.jsonl")
Run = Callable[[Sequence[str]], Ran]


class Stopped(Exception):
    """The rehearsal may not start or go on."""


def execute(command: Sequence[str]) -> Ran:
    done = subprocess.run(
        command,
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return Ran(done.returncode, done.stdout)


def _git(run: Run, *arguments: str) -> str:
    done = run(("git", *arguments))
    if done.exit:
        raise Stopped("Git could not describe this copy")
    return done.log.strip()


def clean_revision(run: Run) -> str:
    """Evidence belongs to one commit. A changed copy has none."""
    if _git(run, "status", "--porcelain"):
        raise Stopped("This copy has changes. Commit or remove them first")
    revision = _git(run, "rev-parse", "HEAD")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise Stopped("Git gave no revision")
    return revision


def _inputs(folder: Path) -> dict[str, str]:
    """Hash the three input files. An answer file beside them stops everything."""
    if not folder.is_dir() or {p.name for p in folder.iterdir()} != set(INPUTS):
        raise Stopped("An input folder must hold only the three input files")
    return {name: sha256((folder / name).read_bytes()).hexdigest() for name in INPUTS}


def _replay(run: Run, source: Path, target: Path, threshold: int) -> dict[str, Any]:
    done = run(
        (
            sys.executable, "-m", "tools.replay", str(source), str(target),
            "--value-threshold-inr", str(threshold),
        )
    )  # fmt: skip
    if done.exit or not (target / "report.json").is_file():
        raise Stopped("The replay did not finish")
    return {
        path.name: sha256(path.read_bytes()).hexdigest()
        for path in sorted(target.iterdir())
    }


def _save(path: Path, value: Mapping[str, Any]) -> None:
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _now() -> str:
    return datetime.now(UTC).isoformat()


def commands(scenarios: Mapping[str, Any]) -> dict[str, tuple[str, ...]]:
    files = sorted(
        {
            check["where"]
            for scenario in scenarios.values()
            for check in scenario["checks"]
            if check["suite"] == "tests"
        }
    )
    suite = (sys.executable, "-m", "tools.ci", "check", "--suite")
    return {
        "tests": (sys.executable, "-m", "pytest", "-v", "--color=no", *files),
        "integration": (*suite, "integration"),
        "browser": (*suite, "browser"),
    }


def rehearse(
    out: Path,
    splits: Mapping[str, Path],
    threshold: int,
    scenarios: Mapping[str, Any],
    run: Run = execute,
) -> dict[str, Any]:
    if set(splits) != set(OPEN_SPLITS):
        raise Stopped("Give exactly the train and the validation inputs")
    validate(scenarios)
    revision, started = clean_revision(run), _now()
    hashes = {name: _inputs(folder) for name, folder in splits.items()}
    if hashes["train"] == hashes["validation"]:
        raise Stopped("Both splits have the same inputs")
    out.mkdir(parents=True)
    replays = {
        name: dict(
            inputs=hashes[name],
            results=_replay(run, splits[name], out / name, threshold),
        )
        for name in OPEN_SPLITS
    }
    ran = {}
    for name, command in commands(scenarios).items():
        print(f"Running {name}", flush=True)
        ran[name] = run(command)
        (out / f"{name}.log").write_text(ran[name].log, encoding="utf-8", newline="\n")
    assert set(ran) == set(SUITES)
    judged = judge(scenarios, ran)
    if clean_revision(run) != revision:
        raise Stopped("The revision changed during the rehearsal")
    record = dict(
        version=1,
        revision=revision,
        started_at=started,
        finished_at=_now(),
        status=overall(judged),
        value_threshold_inr=threshold,
        suites=suites(ran),
        scenarios=judged,
        replays=replays,
        # A person fills these in. This program never does.
        operator_demonstration="pending",
        clinical_witness="pending",
    )
    _save(out / "evidence.json", record)
    (out / "operator-checklist.md").write_text(
        checklist(revision), encoding="utf-8", newline="\n"
    )
    return record


def open_locked(
    source: Path, out: Path, evidence: Path, run: Run = execute
) -> dict[str, Any]:
    """Replay the locked inputs once, for the revision that was rehearsed.

    The note that it was opened is written first. After a crash it stays, and the
    same folder cannot be used again.
    """
    revision = clean_revision(run)
    rehearsed = json.loads(evidence.read_text(encoding="utf-8"))
    if rehearsed.get("revision") != revision:
        raise Stopped("Another revision was rehearsed")
    if rehearsed.get("status") not in ("shown", "pending"):
        raise Stopped("The rehearsal did not show every scenario")
    inputs = _inputs(source)
    if inputs in [replay["inputs"] for replay in rehearsed["replays"].values()]:
        raise Stopped("These inputs were already used in the rehearsal")
    out.mkdir(parents=True)
    record: dict[str, Any] = dict(
        version=1,
        revision=revision,
        rehearsal_sha256=sha256(evidence.read_bytes()).hexdigest(),
        opened_at=_now(),
        inputs=inputs,
        value_threshold_inr=rehearsed["value_threshold_inr"],
        results=None,
    )
    _save(out / "opened.json", record)
    record["results"] = _replay(
        run, source, out / "results", rehearsed["value_threshold_inr"]
    )
    record["finished_at"] = _now()
    _save(out / "opened.json", record)
    return record


def _split(text: str) -> tuple[str, Path]:
    name, found, folder = text.partition("=")
    if not found or name not in OPEN_SPLITS:
        raise argparse.ArgumentTypeError("Use train=FOLDER or validation=FOLDER")
    return name, Path(folder)


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.rehearsal")
    actions = parser.add_subparsers(dest="action", required=True)
    full = actions.add_parser("run", help="rehearse this revision")
    full.add_argument("out", type=Path)
    full.add_argument("--inputs", type=_split, action="append", required=True)
    full.add_argument("--value-threshold-inr", type=int, required=True)
    locked = actions.add_parser("locked", help="open the locked inputs once")
    locked.add_argument("source", type=Path)
    locked.add_argument("out", type=Path)
    locked.add_argument("--evidence", type=Path, required=True)
    given = parser.parse_args(arguments)
    try:
        if given.out.exists():
            raise Stopped("The output folder exists already")
        if given.out.resolve().is_relative_to(ROOT):
            raise Stopped("Write the output outside this copy")
        if given.action == "locked":
            open_locked(given.source, given.out, given.evidence)
            print("Replayed the locked inputs. Give the results to the reviewer.")
            return 0
        scenarios = json.loads(SCENARIOS.read_text(encoding="utf-8"))
        record = rehearse(
            given.out, dict(given.inputs), given.value_threshold_inr, scenarios
        )
    except Stopped as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    for name, scenario in record["scenarios"].items():
        print(f"{name}: {scenario['status']}")
        for check in scenario["checks"]:
            if check["status"] == "missing":
                print(f"  missing: {check['needs']} ({check['suite']})")
        for item in scenario["pending"]:
            print(f"  pending: {item['needs']}. {item['reason']}")
    return int(record["status"] == "missing")


if __name__ == "__main__":
    sys.exit(main())
