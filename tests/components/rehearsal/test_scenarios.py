"""Every scenario names evidence that its source can really give."""

import ast
import json
from typing import Any

import pytest

from tools.rehearsal.__main__ import ROOT, SCENARIOS
from tools.rehearsal.evidence import validate

FOUND: dict[str, Any] = json.loads(SCENARIOS.read_text(encoding="utf-8"))
CHECKS = [
    pytest.param(check, id=f"{name}-{n}")
    for name, scenario in FOUND.items()
    for n, check in enumerate(scenario["checks"])
]


def test_there_are_ten_usable_scenarios() -> None:
    validate(FOUND)
    assert len(FOUND) == 10


@pytest.mark.parametrize("check", CHECKS)
def test_the_named_file_gives_the_evidence_once(check: dict[str, str]) -> None:
    source = (ROOT / check["where"]).read_text(encoding="utf-8")
    if check["where"].endswith(".mjs"):
        lines = [line.strip() for line in source.splitlines()]
        assert lines.count(f'console.log("{check["shows"]}");') == 1
        # Nothing is checked after the evidence.
        assert not any("assert" in x or "await" in x for x in lines[lines.index(
            f'console.log("{check["shows"]}");'):])  # fmt: skip
        return
    tree = ast.parse(source)
    if check["suite"] == "tests":
        path, _, name = check["shows"].partition("::")
        assert path == check["where"]
        assert name in {
            n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
        }
        return
    printed = [
        node.args[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "print"
        and node.args
        and isinstance(node.args[0], ast.Constant)
    ]
    assert printed.count(check["shows"]) == 1
