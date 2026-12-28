"""A rehearsal may only claim what its own suites showed."""

import json
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from tools.rehearsal.__main__ import (
    INPUTS,
    ROOT,
    SPLITS,
    Stopped,
    main,
    open_locked,
    rehearse,
)
from tools.rehearsal.evidence import Ran, judge, overall, validate
from tools.rehearsal.recount import digests
from tools.replay.__main__ import drive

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
        self.damage: Any = changes.pop("damage", lambda target: None)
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
            drive(Path(given[3]), Path(given[4]), int(given[-1]))
            self.damage(Path(given[4]))
            return Ran(self.replay_exit, "")
        return self.ran["tests" if "pytest" in given else given[-1]]


def folder(path: Path, content: str) -> Path:
    """A small history of its own for each content."""
    path.mkdir()
    care = dict(site=content, date="2026-01-05", payer="P", ownership="operator")
    bookings: list[dict[str, Any]] = [
        dict(care, booking_id="B1", outcome="completed", use_number=1, kit_units=1,
             capture="barcode", invoiced_service="FIRST", invoice_due=False),
        dict(care, booking_id="B2", outcome="shortened", use_number=2, kit_units=1,
             capture="manual", invoiced_service=None, invoice_due=True),
        dict(care, booking_id="B3", outcome="missed", use_number=None, kit_units=0,
             capture=None, invoiced_service=None, invoice_due=False),
    ]  # fmt: skip
    rates: list[dict[str, Any]] = [
        dict(site=content, payer="P", service=service, valid_from="2026-01-01",
             amount_inr=amount)
        for service, amount in (("FIRST", 1500), ("REPEAT", 1200))
    ]  # fmt: skip
    stock: list[dict[str, Any]] = [
        dict(count_id="C1", site=content, item="KIT", date="2026-01-05", opening=20,
             receipts=0, issued=2, counted=11, unit_cost_inr=450, cause="waste")
    ]  # fmt: skip
    for name, rows in zip(INPUTS, (bookings, rates, stock), strict=True):
        (path / name).write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def approved(splits: dict[str, Path]) -> dict[str, dict[str, str]]:
    return {name: digests(path) for name, path in splits.items()}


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
    record = rehearse(out, splits, 2000, SCENARIOS, approved(splits), computer)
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
        rehearse(tmp_path / "out", splits, 2000, SCENARIOS, approved(splits), computer)
    assert not (tmp_path / "out/evidence.json").exists()


def test_only_the_two_open_splits_are_accepted(
    tmp_path: Path, splits: dict[str, Path]
) -> None:
    out, computer, known = tmp_path / "out", Computer(), approved(splits)
    third = folder(tmp_path / "third", "third")
    for wrong in (
        {"train": splits["train"]},
        splits | {"test": third},
        {"train": splits["train"], "validation": splits["train"]},
        # The locked inputs under another label.
        {"train": splits["train"], "validation": third},
        {"train": splits["validation"], "validation": splits["train"]},
    ):
        with pytest.raises(Stopped):
            rehearse(out, wrong, 2000, SCENARIOS, known, computer)
    (splits["train"] / "answers.jsonl").write_text("x")
    with pytest.raises(Stopped):
        rehearse(out, splits, 2000, SCENARIOS, known, computer)
    assert not out.exists()
    assert not [c for c in computer.commands if c[0] != "git"]


@pytest.fixture
def evidence(tmp_path: Path, splits: dict[str, Path]) -> Path:
    rehearse(tmp_path / "out", splits, 1500, SCENARIOS, approved(splits), Computer())
    return tmp_path / "out/evidence.json"


@pytest.fixture
def unlock(tmp_path: Path, splits: dict[str, Path]) -> Any:
    def call(
        source: Path, out: Path, evidence: Path, computer: Computer
    ) -> dict[str, Any]:
        openings = tmp_path / "openings"
        return open_locked(
            source, out, evidence, SCENARIOS, approved(splits), openings, computer
        )

    return call


def test_the_locked_inputs_open_once_with_the_rehearsed_limit(
    tmp_path: Path, evidence: Path, unlock: Any
) -> None:
    source, out = folder(tmp_path / "locked", "locked"), tmp_path / "final"
    noted: list[Any] = []
    computer = Computer(
        on_replay=lambda: noted.append(json.loads((out / "opened.json").read_text()))
    )
    record = unlock(source, out, evidence, computer)
    # The note was there before the replay began.
    assert noted[0]["results"] is None and noted[0]["revision"] == HEAD
    assert record["results"] and record["value_threshold_inr"] == 1500
    assert record["recounted"] == {"billing": 2, "stock": 1, "weekly": 1}
    assert computer.commands[-1][-1] == "1500"
    with pytest.raises(Stopped, match="exists already"):
        unlock(source, out, evidence, Computer())


def test_a_failed_opening_stays_on_record(
    tmp_path: Path, evidence: Path, unlock: Any
) -> None:
    source, out = folder(tmp_path / "locked", "locked"), tmp_path / "final"
    with pytest.raises(Stopped):
        unlock(source, out, evidence, Computer(replay_exit=1))
    note = (out / "opened.json").read_text()
    assert json.loads(note)["results"] is None
    shutil.rmtree(out / "results")
    with pytest.raises(Stopped, match="exists already"):
        unlock(source, out, evidence, Computer())
    assert (out / "opened.json").read_text() == note


def test_the_locked_inputs_stay_closed_otherwise(
    tmp_path: Path, evidence: Path, splits: dict[str, Path], unlock: Any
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
            unlock(inputs, out, given, computer)
        assert not [c for c in computer.commands if c[0] != "git"]
    assert not out.exists()


def test_another_folder_gives_no_second_opening(
    tmp_path: Path, evidence: Path, unlock: Any
) -> None:
    source = folder(tmp_path / "locked", "locked")
    with pytest.raises(Stopped, match="did not finish"):
        unlock(source, tmp_path / "a", evidence, Computer(replay_exit=1))
    # Neither elsewhere nor as a copy, although the first try failed.
    copy = shutil.copytree(source, tmp_path / "copy")
    for inputs in (source, copy):
        computer = Computer()
        with pytest.raises(Stopped, match="already opened"):
            unlock(inputs, tmp_path / "b", evidence, computer)
        assert not [c for c in computer.commands if c[0] != "git"]
    assert not (tmp_path / "b").exists()


def _empty(record: dict[str, Any], out: Path) -> None:
    record["replays"] = {}


def _no_scenarios(record: dict[str, Any], out: Path) -> None:
    record["scenarios"] = {}


def _no_suites(record: dict[str, Any], out: Path) -> None:
    del record["suites"]


def _other_log(record: dict[str, Any], out: Path) -> None:
    (out / "browser.log").write_text("Read two.\nMore\n")


def _other_result(record: dict[str, Any], out: Path) -> None:
    (out / "validation/billing.jsonl").write_text("")


def _failed(record: dict[str, Any], out: Path) -> None:
    record["suites"]["integration"]["exit"] = 1


def _other_limit(record: dict[str, Any], out: Path) -> None:
    record["value_threshold_inr"] = 15_000


def _other_revision(record: dict[str, Any], out: Path) -> None:
    # Somebody writes the present revision into a rehearsal of an older one.
    page = out / "operator-checklist.md"
    page.write_text(page.read_text(encoding="utf-8").replace(HEAD, "b" * 40))


@pytest.mark.parametrize(
    "change",
    [
        _empty, _no_scenarios, _no_suites, _other_log, _other_result, _failed,
        _other_limit, _other_revision,
    ],
)  # fmt: skip
def test_evidence_that_nothing_supports_opens_nothing(
    tmp_path: Path, evidence: Path, unlock: Any, change: Any
) -> None:
    record = json.loads(evidence.read_text(encoding="utf-8"))
    change(record, evidence.parent)
    evidence.write_text(json.dumps(record), encoding="utf-8")
    source, computer = folder(tmp_path / "locked", "locked"), Computer()
    with pytest.raises(Stopped):
        unlock(source, tmp_path / "final", evidence, computer)
    assert not [c for c in computer.commands if c[0] != "git"]
    assert not (tmp_path / "openings").exists()


def _report(target: Path, change: Any) -> None:
    path = target / "report.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    change(report)
    path.write_text(json.dumps(report), encoding="utf-8")


def _wrong_line(name: str, old: str, new: str) -> Any:
    """The report agrees with the wrong export, so only the raw rows can tell."""

    def damage(target: Path) -> None:
        path = target / name
        text = path.read_text(encoding="utf-8")
        assert old in text
        path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
        digest = digests(target)[name]
        _report(target, lambda report: report["results"].update({name: digest}))

    return damage


@pytest.mark.parametrize(
    "damage",
    [
        lambda target: (target / "weekly.jsonl").unlink(),
        lambda target: (target / "extra.txt").write_text("x"),
        lambda target: (target / "stock.jsonl").write_text(""),
        lambda target: _report(target, lambda r: r["inputs"].update({"rates.jsonl": "0"})),
        lambda target: _report(target, lambda r: r["totals"]["stock"].update(value=0)),
        _wrong_line("billing.jsonl", "overdue", "pending"),
        _wrong_line("stock.jsonl", '"value"', '"repeat"'),
        _wrong_line("weekly.jsonl", '"verified":1', '"verified":2'),
    ],
    ids=["missing", "extra", "emptied", "inputs", "totals", "billing", "stock", "weekly"],
)  # fmt: skip
def test_a_wrong_result_of_one_split_stops_the_rehearsal(
    tmp_path: Path, splits: dict[str, Path], damage: Any
) -> None:
    computer = Computer(damage=damage)
    with pytest.raises(Stopped):
        rehearse(tmp_path / "out", splits, 2000, SCENARIOS, approved(splits), computer)
    assert not (tmp_path / "out/evidence.json").exists()


def test_an_input_that_changes_during_the_replay_is_noticed(
    tmp_path: Path, splits: dict[str, Path]
) -> None:
    known = approved(splits)
    rates = splits["train"] / "rates.jsonl"
    computer = Computer(
        damage=lambda target: rates.write_text(rates.read_text() + "\n")
    )
    with pytest.raises(Stopped, match="changed during"):
        rehearse(tmp_path / "out", splits, 2000, SCENARIOS, known, computer)


def test_the_approved_splits_are_two_complete_histories() -> None:
    found = json.loads(SPLITS.read_text(encoding="utf-8"))
    assert set(found) == {"train", "validation"}
    assert all(set(split) == set(INPUTS) for split in found.values())
    digests_of_all = [d for split in found.values() for d in split.values()]
    assert all(len(d) == 64 for d in digests_of_all)
    assert found["train"] != found["validation"]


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
