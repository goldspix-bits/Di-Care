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
from tools.rehearsal.recount import Mismatch, digests, recount

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = ROOT / "tests/system/scenarios.json"
# The hashes of the inputs that everybody may use. Whatever is not here is locked.
SPLITS = ROOT / "tests/system/splits.json"
OPENINGS = Path.home() / ".di-care" / "locked-openings"
VERSION = 2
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


def _replay(
    run: Run, source: Path, target: Path, inputs: dict[str, str], threshold: int
) -> dict[str, Any]:
    done = run(
        (
            sys.executable, "-m", "tools.replay", str(source), str(target),
            "--value-threshold-inr", str(threshold),
        )
    )  # fmt: skip
    if done.exit or not (target / "report.json").is_file():
        raise Stopped("The replay did not finish")
    try:
        rows = recount(source, target, inputs, threshold)
    except (Mismatch, KeyError, ValueError, OSError) as error:
        reason = error if isinstance(error, Mismatch) else "The results are unclear"
        raise Stopped(f"{reason}") from error
    # Somebody may have exchanged a file while the replay ran.
    if _inputs(source) != inputs:
        raise Stopped("The inputs changed during the replay")
    return dict(inputs=inputs, results=digests(target), recounted=rows)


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
    approved: Mapping[str, Mapping[str, str]],
    run: Run = execute,
) -> dict[str, Any]:
    if set(splits) != set(OPEN_SPLITS):
        raise Stopped("Give exactly the train and the validation inputs")
    validate(scenarios)
    revision, started = clean_revision(run), _now()
    hashes = {name: _inputs(folder) for name, folder in splits.items()}
    for name in OPEN_SPLITS:
        # A wrong label could open the locked inputs before their time.
        if hashes[name] != approved[name]:
            raise Stopped(f"These are not the approved {name} inputs")
    out.mkdir(parents=True)
    replays = {
        name: _replay(run, splits[name], out / name, hashes[name], threshold)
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
        version=VERSION,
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


def _confirm(
    evidence: Path,
    revision: str,
    scenarios: Mapping[str, Any],
    approved: Mapping[str, Mapping[str, str]],
) -> dict[str, Any]:
    """Judge the rehearsal again from its own logs and results.

    What the file says about itself is not enough. It must be the folder that the
    rehearsal left, complete and unchanged.
    """
    folder = evidence.parent
    try:
        record: dict[str, Any] = json.loads(evidence.read_text(encoding="utf-8"))
        if record["version"] != VERSION or record["revision"] != revision:
            raise Stopped("Another revision was rehearsed")
        # The rehearsal wrote this page for its own revision, and people work from it.
        page = (folder / "operator-checklist.md").read_text(encoding="utf-8")
        if f"Revision: {revision}" not in page.splitlines():
            raise Stopped("The checklist belongs to another rehearsal")
        ran = {
            name: Ran(
                record["suites"][name]["exit"],
                (folder / f"{name}.log").read_bytes().decode("utf-8"),
            )
            for name in SUITES
        }
        judged = judge(scenarios, ran)
        if suites(ran) != record["suites"] or judged != record["scenarios"]:
            raise Stopped("The evidence does not follow from the logs beside it")
        if overall(judged) == "missing" or record["status"] != overall(judged):
            raise Stopped("The rehearsal did not show every scenario")
        if set(record["replays"]) != set(OPEN_SPLITS):
            raise Stopped("The rehearsal did not replay both splits")
        for name, replay in record["replays"].items():
            if (
                replay["inputs"] != approved[name]
                or replay["results"] != digests(folder / name)
                or not all(
                    replay["recounted"][n] for n in ("billing", "stock", "weekly")
                )
            ):
                raise Stopped(f"The {name} results are not the rehearsed ones")
            report = json.loads((folder / name / "report.json").read_bytes())
            limit = record["value_threshold_inr"]
            if type(limit) is not int or report["value_threshold_inr"] != limit:
                raise Stopped(f"The {name} replay had another limit")
    except (KeyError, TypeError, ValueError, OSError) as error:
        raise Stopped("The evidence is incomplete") from error
    return record


def _claim(openings: Path, inputs: Mapping[str, str], note: Mapping[str, Any]) -> None:
    """Note the opening where every later run of this account finds it."""
    openings.mkdir(parents=True, exist_ok=True)
    # Rates alone can be the same in two histories.
    for name in ("bookings.jsonl", "stock.jsonl"):
        try:
            with (openings / f"{inputs[name]}.json").open(
                "x", encoding="utf-8"
            ) as file:
                json.dump(note, file)
        except FileExistsError as error:
            raise Stopped("These inputs were already opened once") from error


def open_locked(
    source: Path,
    out: Path,
    evidence: Path,
    scenarios: Mapping[str, Any],
    approved: Mapping[str, Mapping[str, str]],
    openings: Path = OPENINGS,
    run: Run = execute,
) -> dict[str, Any]:
    """Replay the locked inputs once, for the revision that was rehearsed.

    The opening is noted before anything is read by the rules. The note stays after a
    crash, and no other output folder gives a second try.
    """
    revision = clean_revision(run)
    rehearsed = _confirm(evidence, revision, scenarios, approved)
    inputs = _inputs(source)
    used = [digest for split in approved.values() for digest in split.values()]
    if inputs["bookings.jsonl"] in used or inputs["stock.jsonl"] in used:
        raise Stopped("These inputs were already used in the rehearsal")
    if out.exists():
        raise Stopped("The output folder exists already")
    _claim(openings, inputs, dict(revision=revision, opened_at=_now(), inputs=inputs))
    out.mkdir(parents=True)
    record: dict[str, Any] = dict(
        version=VERSION,
        revision=revision,
        rehearsal_sha256=sha256(evidence.read_bytes()).hexdigest(),
        opened_at=_now(),
        inputs=inputs,
        value_threshold_inr=rehearsed["value_threshold_inr"],
        results=None,
    )
    _save(out / "opened.json", record)
    done = _replay(
        run, source, out / "results", inputs, rehearsed["value_threshold_inr"]
    )
    record |= {name: done[name] for name in ("results", "recounted")}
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
        scenarios = json.loads(SCENARIOS.read_text(encoding="utf-8"))
        approved = json.loads(SPLITS.read_text(encoding="utf-8"))
        if given.action == "locked":
            open_locked(given.source, given.out, given.evidence, scenarios, approved)
            print("Replayed the locked inputs. Give the results to the reviewer.")
            return 0
        record = rehearse(
            given.out,
            dict(given.inputs),
            given.value_threshold_inr,
            scenarios,
            approved,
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
