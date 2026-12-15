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


@pytest.mark.parametrize("language", ["python", "typescript"])
def test_removed_test_identity_blocks_even_with_another_passing_case(
    language: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tools.review.gate import check_test_identities

    monkeypatch.setenv(
        "DI_CARE_TYPESCRIPT",
        str(Path("web/node_modules/typescript/lib/typescript.js").resolve()),
    )
    if language == "python":
        path = "tests/test_demo.py"
        first = b"def test_one(): pass\n"
        second = b"def test_two(): pass\n"
    else:
        path = "web/src/demo.test.ts"
        first = b'import test from "node:test";\ntest("one", () => {});\n'
        second = b'test("two", () => {});\n'
    check_test_identities(path, first, first + second)
    for replacement in (first, b""):
        with pytest.raises(GateError, match="test"):
            check_test_identities(path, first + second, replacement)


def test_receipt_rejects_equal_revisions_and_noncanonical_identities() -> None:
    base, head, digest = "a" * 40, "b" * 40, "c" * 64
    for sha, reviewer, builder in (
        (base, "review", "build"),
        (head, "Review", "review"),
        (head, "review ", "build"),
        (head, "review", " build"),
    ):
        with pytest.raises(GateError):
            verify_receipt(
                dict(
                    base=base,
                    head=sha,
                    digest=digest,
                    reviewer=reviewer,
                    decision="PASS",
                ),
                base,
                sha,
                digest,
                reviewer,
                builder,
            )
