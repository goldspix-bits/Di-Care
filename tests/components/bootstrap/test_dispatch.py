import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
PASSING_PYTHON = "def test_pass():\n    assert True\n"
PASSING_WEB = 'import test from "node:test";\ntest("passes", () => {});\n'


@pytest.fixture
def isolated_checkout(tmp_path: Path) -> Path:
    shutil.copytree(
        ROOT / "tools" / "ci",
        tmp_path / "tools" / "ci",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (tmp_path / "tests/components/bootstrap").mkdir(parents=True)
    (tmp_path / "web/src/health").mkdir(parents=True)
    (tmp_path / "web/package.json").write_text('{"type":"module"}', encoding="utf-8")
    return tmp_path


def dispatch(checkout: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "tools.ci", "check", *args],
        cwd=checkout,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (("--suite", "unknown"), "invalid choice"),
        (("--suite", "focused", "--component", "unknown"), "Unknown component"),
    ],
)
def test_dispatch_rejects_unavailable_selection(
    isolated_checkout: Path, arguments: tuple[str, ...], message: str
) -> None:
    result = dispatch(isolated_checkout, *arguments)

    assert result.returncode != 0
    assert message in result.stderr


def test_unregistered_browser_job_is_rejected(isolated_checkout: Path) -> None:
    registration = isolated_checkout / "tools/ci/service_jobs.py"
    text = registration.read_text(encoding="utf-8")
    registration.write_text(
        text.replace(
            '    "browser": (sys.executable, "-m", "tools.ci.services.browser"),\n', ""
        ),
        encoding="utf-8",
    )
    result = dispatch(isolated_checkout, "--suite", "browser")
    assert result.returncode != 0
    assert "suite unavailable" in result.stderr


@pytest.mark.parametrize("exit_code", [0, 7])
def test_dispatch_runs_registered_browser_job(
    isolated_checkout: Path, exit_code: int
) -> None:
    service = isolated_checkout / "tools/ci/services/browser.py"
    service.write_text(
        f'import sys\nprint("browser job invoked")\nsys.exit({exit_code})\n',
        encoding="utf-8",
    )
    result = dispatch(isolated_checkout, "--suite", "browser")
    assert (result.returncode == 0) == (exit_code == 0)
    assert "browser job invoked" in result.stdout


def test_dispatch_runs_registered_integration_job(isolated_checkout: Path) -> None:
    service = isolated_checkout / "tools/ci/services/environment.py"
    service.write_text('print("integration job invoked")\n', encoding="utf-8")

    result = dispatch(isolated_checkout, "--suite", "integration")

    assert result.returncode == 0
    assert "integration job invoked" in result.stdout


@pytest.mark.parametrize(
    ("python_test", "web_test", "message"),
    [
        ("# empty", PASSING_WEB, "exited 5"),
        ("def test_fails():\n    assert False", PASSING_WEB, "assert False"),
        (
            'import pytest\n\ndef test_skip():\n    pytest.skip("omitted")',
            PASSING_WEB,
            "must all run and pass",
        ),
        (PASSING_PYTHON, None, "No web tests collected"),
        (PASSING_PYTHON, "export {};", "No web tests collected"),
        (
            PASSING_PYTHON,
            'import test from "node:test";\ntest("fails", () => { throw Error("failed"); });',
            "FAIL fails",
        ),
        (
            PASSING_PYTHON,
            'import test from "node:test";\ntest.skip("omitted", () => {});',
            "exited 1",
        ),
    ],
)
def test_dispatch_rejects_incomplete_or_failed_tests(
    isolated_checkout: Path,
    python_test: str,
    web_test: str | None,
    message: str,
) -> None:
    (isolated_checkout / "tests/components/bootstrap/test_trial.py").write_text(
        python_test, encoding="utf-8"
    )
    if web_test is not None:
        (isolated_checkout / "web/src/health/trial.test.ts").write_text(
            web_test, encoding="utf-8"
        )

    result = dispatch(
        isolated_checkout, "--suite", "focused", "--component", "bootstrap"
    )

    assert result.returncode != 0
    assert message in result.stdout + result.stderr
