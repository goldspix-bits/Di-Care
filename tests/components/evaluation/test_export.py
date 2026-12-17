import json
import subprocess
import sys
from pathlib import Path

import pytest

FIXTURE = Path("tests/governance/example.json")


def export(
    challenge: Path, observations: list[dict[str, object]]
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "tools.evaluation", str(challenge)],
        input="\n".join(json.dumps(row) for row in observations),
        capture_output=True,
        text=True,
    )


def test_export() -> None:
    challenge = json.loads(FIXTURE.read_text())
    rows = [
        {"run": challenge["run"], "case": case, "value": 2}
        for case in challenge["cases"]
    ]
    result = export(FIXTURE, rows)
    assert result.returncode == 0
    assert json.loads(result.stdout)["observations"] == rows


@pytest.mark.parametrize(
    "fault", ["missing", "duplicate", "extra", "stale", "text", "leak"]
)
def test_rejects_invalid_stream(fault: str) -> None:
    challenge = json.loads(FIXTURE.read_text())
    rows = [
        {"run": challenge["run"], "case": case, "value": 2}
        for case in challenge["cases"]
    ]
    if fault == "missing":
        rows.pop()
    elif fault == "duplicate":
        rows.append(rows[0])
    elif fault == "extra":
        rows[0]["case"] = "00000000-0000-4000-8000-000000000009"
    elif fault == "stale":
        rows[0]["run"] = "00000000-0000-4000-8000-000000000098"
    elif fault == "text":
        rows[0]["value"] = "private-example"
    else:
        rows[0]["note"] = "private-example"
    result = export(FIXTURE, rows)
    assert result.returncode != 0 and result.stdout == ""
    assert "private-example" not in result.stderr


@pytest.mark.parametrize(
    "value", [True, False, None, 1.5, 2**31, -(2**31) - 1, {"text": "private-example"}]
)
def test_metric_domain(value: object) -> None:
    challenge = json.loads(FIXTURE.read_text())
    result = export(
        FIXTURE,
        [{"run": challenge["run"], "case": challenge["cases"][0], "value": value}],
    )
    assert result.returncode == 1 and result.stdout == ""
    assert result.stderr.strip() == "Invalid evaluation input."


@pytest.mark.parametrize(
    "change",
    [
        {"version": True},
        {"version": 2},
        {"cases": []},
        {"cases": ["name"]},
        {"run": "name"},
        {"revision": "a" * 39},
        {"image": "B" * 64},
        {"cases": ["00000000-0000-4000-8000-000000000001"] * 2},
        {"note": "private-example"},
    ],
)
def test_invalid_challenge(change: dict[str, object], tmp_path: Path) -> None:
    challenge = json.loads(FIXTURE.read_text())
    path = tmp_path / "challenge.json"
    path.write_text(json.dumps({**challenge, **change}))
    result = export(
        path, [{"run": challenge["run"], "case": challenge["cases"][0], "value": 0}]
    )
    assert result.returncode == 1 and result.stdout == ""
    assert result.stderr.strip() == "Invalid evaluation input."


def test_order_and_bounds(tmp_path: Path) -> None:
    challenge = json.loads(FIXTURE.read_text())
    challenge["cases"].append("00000000-0000-4000-8000-000000000002")
    path = tmp_path / "challenge.json"
    path.write_text(json.dumps(challenge))
    rows = [
        {"run": challenge["run"], "case": case, "value": value}
        for case, value in zip(challenge["cases"], [-(2**31), 2**31 - 1], strict=True)
    ]
    result = export(path, list(reversed(rows)))
    assert result.returncode == 0
    assert json.loads(result.stdout) == {
        k: v for k, v in challenge.items() if k != "cases"
    } | {"observations": rows}


@pytest.mark.parametrize(
    "line",
    [
        b'{"run":"00000000-0000-4000-8000-000000000099","case":"00000000-0000-4000-8000-000000000001","value":1,"value":2}',
        b" " * 1025,
        b"\xff",
        b"\n",
    ],
)
def test_rejects_invalid_encoding_or_framing(line: bytes) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "tools.evaluation", str(FIXTURE)],
        input=line,
        capture_output=True,
    )
    assert result.returncode == 1 and result.stdout == b""
    assert result.stderr.strip() == b"Invalid evaluation input."
