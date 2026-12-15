import subprocess
from pathlib import Path

import pytest

from tools.review.dependencies import check_results
from tools.review.gate import GateError, inspect_diff, verify_receipt, verify_scope


def test_prefix_collision_is_outside_assigned_scope() -> None:
    with pytest.raises(GateError, match="scope"):
        verify_scope(["app/healthcare/routes.py"], ["app/health/"])


def test_valid_review_and_stale_or_unauthorized_receipts() -> None:
    base, head, digest = "a" * 40, "b" * 40, "c" * 64
    receipt = dict(
        base=base, head=head, digest=digest, decision="PASS", reviewer="review"
    )
    verify_receipt(receipt, base, head, digest, "review", "build")
    for key, value in (
        ("decision", "FAIL"),
        ("head", base),
        ("base", head),
        ("digest", "d" * 64),
        ("reviewer", "build"),
    ):
        with pytest.raises(GateError):
            verify_receipt(
                {**receipt, key: value}, base, head, digest, "review", "build"
            )
    with pytest.raises(GateError):
        verify_receipt(receipt, base, head, digest, "review", "review")


def test_missing_or_vulnerable_dependency_blocks() -> None:
    queries: list[dict[str, object]] = [{"version": "1"}]
    check_results(queries, {"results": [{}]})
    result: object
    for result in (
        {},
        {"results": []},
        {"results": [{"error": "unavailable"}]},
        {"results": [{"vulns": [{"id": "example"}]}]},
    ):
        with pytest.raises(GateError):
            check_results(queries, result)


def test_candidate_diff_enforces_scope_redaction_and_existing_tests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], text=True).strip()

    git("init", "-q")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    test = Path("tests/test_example.py")
    test.parent.mkdir()
    test.write_text("def test_ok(): pass\n")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    path = Path("README.md")
    path.write_text("public")
    git("add", ".")
    git("commit", "-qm", "public")
    head = git("rev-parse", "HEAD")
    inspect_diff(base, head, ["README.md"])
    with pytest.raises(GateError, match="scope"):
        inspect_diff(base, head, ["tools/"])
    path.write_text("REDACTION_" + "SENTINEL")
    git("commit", "-qam", "fixture")
    with pytest.raises(GateError, match="redaction"):
        inspect_diff(head, git("rev-parse", "HEAD"), ["README.md"])
    test.unlink()
    git("commit", "-qam", "remove")
    with pytest.raises(GateError, match="test file"):
        inspect_diff(git("rev-parse", "HEAD^"), git("rev-parse", "HEAD"), ["tests/"])
