"""A rehearsal may only claim what its own suites showed."""

import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from tools.rehearsal.__main__ import (
    INPUTS,
    ROOT,
    Stopped,
    main,
    open_locked,
    rehearse,
)
from tools.rehearsal.evidence import Ran, judge, overall, validate

HEAD = "a" * 40
SCENARIOS: dict[str, Any] = {
    "one": dict(
        title="One",
        checks=[
            dict(needs="n1", suite="integration", shows="Verified one.", where="x"),
            dict(needs="n2", suite="tests", shows="tests/a.py::test_b", where="tests/a.py"),
        ],
        pending=[],
    ),
    "two": dict(
        title="Two",
        checks=[dict(needs="n3", suite="browser", shows="Read two.", where="y")],
        pending=[dict(needs="A person", reason="Only a person can.")],
    ),
}  # fmt: skip
GOOD = {
    "tests": Ran(0, "tests/a.py::test_b PASSED   [100%]\n"),
    "integration": Ran(0, "noise\n  Verified one.  \n"),
    "browser": Ran(0, "Read two.\n"),
}


class Computer:
    """Stands in for git, the replay and the suites. Records every command."""

    def __init__(self, **changes: Any) -> None:
        self.ran: dict[str, Ran] = GOOD | changes.pop("ran", {})
        self.status: list[str] = changes.pop("status", [])
        self.replay_exit = changes.pop("replay_exit", 0)
        self.heads: list[str] = changes.pop("heads", [])
        self.commands: list[tuple[str, ...]] = []
        self.on_replay: Any = changes.pop("on_replay", lambda: None)
        assert not changes

    def __call__(self, command: Sequence[str]) -> Ran:
        given = tuple(command)
        self.commands.append(given)
        if given[:2] == ("git", "status"):
            return Ran(0, self.status.pop(0) if self.status else "")
        if given[0] == "git":
            return Ran(0, (self.heads.pop(0) if self.heads else HEAD) + "\n")
        assert given[0] == sys.executable
        if "tools.replay" in given:
            self.on_replay()
            # What a failed replay leaves behind counts for nothing.
            target = Path(given[4])
            target.mkdir()
            (target / "report.json").write_text(given[3])
            return Ran(self.replay_exit, "")
        return self.ran["tests" if "pytest" in given else given[-1]]


def folder(path: Path, content: str) -> Path:
    path.mkdir()
    for name in INPUTS:
        (path / name).write_text(content)
    return path


@pytest.fixture
def splits(tmp_path: Path) -> dict[str, Path]:
    return {n: folder(tmp_path / n, n) for n in ("train", "validation")}


def statuses(ran: dict[str, Ran]) -> dict[str, str]:
    return {name: s["status"] for name, s in judge(SCENARIOS, ran).items()}


def test_everything_shown_leaves_only_the_named_gap() -> None:
    judged = judge(SCENARIOS, GOOD)
    assert statuses(GOOD) == {"one": "shown", "two": "pending"}
    assert overall(judged) == "pending"
    assert overall({"one": judged["one"]}) == "shown"
    assert judged["two"]["pending"][0]["reason"] == "Only a person can."


@pytest.mark.parametrize(
    ("changed", "one", "two"),
    [
        ({"integration": Ran(0, "noise\n")}, "missing", "pending"),
        # The line alone is worth nothing if the suite failed later.
        ({"integration": Ran(1, "Verified one.\n")}, "missing", "pending"),
        ({"integration": Ran(0, "Not Verified one.\n")}, "missing", "pending"),
        ({"tests": Ran(0, "tests/a.py::test_b SKIPPED\n")}, "missing", "pending"),
        ({"tests": Ran(0, "tests/a.py::test_bc PASSED\n")}, "missing", "pending"),
        # Evidence of one suite does not count for another.
        ({"browser": Ran(0, ""), "integration": Ran(0, "Verified one.\nRead two.")},
         "shown", "missing"),
    ],
)  # fmt: skip
def test_a_missing_result_is_found(changed: dict[str, Ran], one: str, two: str) -> None:
    assert statuses(GOOD | changed) == {"one": one, "two": two}
    assert overall(judge(SCENARIOS, GOOD | changed)) == "missing"


def test_a_suite_that_never_ran_is_missing() -> None:
    assert statuses({k: v for k, v in GOOD.items() if k != "browser"}) == {
        "one": "shown",
        "two": "missing",
    }


@pytest.mark.parametrize(
    "broken",
    [
        {},
        {"x": dict(title="", checks=[], pending=[])},
        {"x": SCENARIOS["one"] | {"pending": [dict(needs="A", reason=" ")]}},
        {"x": dict(title="", pending=[], checks=[dict(needs="", suite="other", shows="a")])},
        {"x": dict(title="", pending=[], checks=[dict(needs="", suite="tests", shows=" ")])},
    ],
)  # fmt: skip
def test_a_scenario_cannot_pass_by_itself(broken: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        validate(broken)


def test_the_record_binds_everything_to_one_revision(
    tmp_path: Path, splits: dict[str, Path]
) -> None:
    computer, out = Computer(), tmp_path / "out"
    record = rehearse(out, splits, 2000, SCENARIOS, computer)
    assert json.loads((out / "evidence.json").read_text(encoding="utf-8")) == record
    assert (record["revision"], record["status"]) == (HEAD, "pending")
    assert record["operator_demonstration"] == record["clinical_witness"] == "pending"
    assert set(record["suites"]) == {"tests", "integration", "browser"}
    assert set(record["replays"]) == {"train", "validation"}
    assert (out / "integration.log").read_text() == GOOD["integration"].log
    page = (out / "operator-checklist.md").read_text(encoding="utf-8")
    assert "PENDING" in page and HEAD in page and "| yes" not in page
    replays = [c for c in computer.commands if "tools.replay" in c]
    assert [c[3] for c in replays] == [str(splits[n]) for n in ("train", "validation")]
    assert all(c[-1] == "2000" for c in replays)


@pytest.mark.parametrize(
    "computer",
    [
        Computer(status=[" M app/main.py"]),
        Computer(status=["", "?? new.py"]),
        Computer(heads=[HEAD, "b" * 40]),
        Computer(heads=["main", "main"]),
        Computer(replay_exit=1),
    ],
    ids=["changed", "changed later", "moved", "no revision", "replay"],
)
def test_no_record_without_a_clean_finished_run(
    tmp_path: Path, splits: dict[str, Path], computer: Computer
) -> None:
    with pytest.raises(Stopped):
        rehearse(tmp_path / "out", splits, 2000, SCENARIOS, computer)
    assert not (tmp_path / "out/evidence.json").exists()


def test_only_the_two_open_splits_are_accepted(
    tmp_path: Path, splits: dict[str, Path]
) -> None:
    out, computer = tmp_path / "out", Computer()
    third = folder(tmp_path / "third", "third")
    for wrong in (
        {"train": splits["train"]},
        splits | {"test": third},
        {"train": splits["train"], "validation": splits["train"]},
    ):
        with pytest.raises(Stopped):
            rehearse(out, wrong, 2000, SCENARIOS, computer)
    (splits["train"] / "answers.jsonl").write_text("x")
    with pytest.raises(Stopped):
        rehearse(out, splits, 2000, SCENARIOS, computer)
    assert not out.exists()
    assert not [c for c in computer.commands if c[0] != "git"]


@pytest.fixture
def evidence(tmp_path: Path, splits: dict[str, Path]) -> Path:
    rehearse(tmp_path / "out", splits, 1500, SCENARIOS, Computer())
    return tmp_path / "out/evidence.json"


def test_the_locked_inputs_open_once_with_the_rehearsed_limit(
    tmp_path: Path, evidence: Path
) -> None:
    source, out = folder(tmp_path / "locked", "locked"), tmp_path / "final"
    noted: list[Any] = []
    computer = Computer(
        on_replay=lambda: noted.append(json.loads((out / "opened.json").read_text()))
    )
    record = open_locked(source, out, evidence, computer)
    # The note was there before the replay began.
    assert noted[0]["results"] is None and noted[0]["revision"] == HEAD
    assert record["results"] and record["value_threshold_inr"] == 1500
    assert computer.commands[-1][-1] == "1500"
    with pytest.raises(FileExistsError):
        open_locked(source, out, evidence, Computer())


def test_a_failed_opening_stays_on_record(tmp_path: Path, evidence: Path) -> None:
    source, out = folder(tmp_path / "locked", "locked"), tmp_path / "final"
    with pytest.raises(Stopped):
        open_locked(source, out, evidence, Computer(replay_exit=1))
    note = (out / "opened.json").read_text()
    assert json.loads(note)["results"] is None
    (out / "results/report.json").unlink()
    (out / "results").rmdir()
    with pytest.raises(FileExistsError):
        open_locked(source, out, evidence, Computer())
    assert (out / "opened.json").read_text() == note


def test_the_locked_inputs_stay_closed_otherwise(
    tmp_path: Path, evidence: Path, splits: dict[str, Path]
) -> None:
    source, out = folder(tmp_path / "locked", "locked"), tmp_path / "final"
    known = json.loads(evidence.read_text(encoding="utf-8"))
    missing = tmp_path / "missing.json"
    missing.write_text(json.dumps(known | {"status": "missing"}))
    answers = folder(tmp_path / "answers", "locked")
    (answers / "expected.jsonl").write_text("x")
    for inputs, given, computer in (
        (source, evidence, Computer(status=["?? x"])),
        (source, evidence, Computer(heads=["b" * 40])),
        (source, missing, Computer()),
        (splits["validation"], evidence, Computer()),
        (answers, evidence, Computer()),
    ):
        with pytest.raises(Stopped):
            open_locked(inputs, out, given, computer)
        assert not [c for c in computer.commands if c[0] != "git"]
    assert not out.exists()


def test_the_command_refuses_a_locked_split_and_unsafe_folders(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    given = ["--inputs", f"train={tmp_path}", "--value-threshold-inr", "2000"]
    with pytest.raises(SystemExit):
        main(["run", str(tmp_path / "o"), *given, "--inputs", f"test={tmp_path}"])
    assert main(["run", str(tmp_path), *given]) == 1
    assert "exists already" in capsys.readouterr().err
    assert main(["run", str(ROOT / "evidence-of-a-run"), *given]) == 1
    assert "outside this copy" in capsys.readouterr().err
