import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from tools.ci.service_jobs import SERVICE_JOBS

ROOT = Path(__file__).resolve().parents[2]
PYTHON_TESTS = Path("tests/components")
WEB_TESTS = Path("web/src")
WEB_TEST_DIRECTORIES = {"bootstrap": "health"}
SUITES = ("static", "focused", "impacted", "integration", "browser", "regression")


class CheckError(Exception):
    pass


def run(*command: str, cwd: Path = ROOT, capture: bool = False) -> str:
    executable = shutil.which(command[0])
    if executable is None:
        raise CheckError(f"Required executable unavailable: {command[0]}")
    print(f"> {' '.join(command)}", flush=True)
    result = subprocess.run(
        (executable, *command[1:]),
        cwd=cwd,
        encoding="utf-8",
        capture_output=capture,
        check=False,
    )
    if result.returncode:
        if capture:
            print(result.stdout, end="")
            print(result.stderr, end="", file=sys.stderr)
        raise CheckError(f"{command[0]} exited {result.returncode}")
    return result.stdout if capture else ""


def components() -> set[str]:
    return set(WEB_TEST_DIRECTORIES) | {
        path.name
        for path in (ROOT / PYTHON_TESTS).iterdir()
        if path.is_dir() and not path.name.startswith((".", "_"))
    }


def impacted(base: str, available: set[str]) -> set[str]:
    if not re.fullmatch(r"[0-9a-f]{40}", base):
        raise CheckError("--base must be a full Git commit SHA")
    run("git", "merge-base", "--is-ancestor", base, "HEAD")
    run(sys.executable, "-m", "tools.contracts.generate", "--check", "--git-base", base)
    paths = run(
        "git", "diff", "--no-renames", "--name-only", "-z", base, "--", capture=True
    )
    paths += run(
        "git",
        "ls-files",
        "--others",
        "--exclude-standard",
        "-z",
        "--",
        ".",
        ":(exclude)web/node_modules/**",
        capture=True,
    )
    selected = set()
    shared_change = False
    for name in paths.split("\0"):
        if not name or name.startswith("docs/") or name == "README.md":
            continue
        path = Path(name)
        if path.is_relative_to(PYTHON_TESTS) and len(path.parts) > 3:
            component = path.parts[2]
            if component not in available:
                raise CheckError(f"Missing test component: {component}")
            selected.add(component)
        else:
            # Shared code and dependency changes conservatively affect every component.
            shared_change = True
    return available if shared_change else selected


def static() -> None:
    npm = "npm.cmd" if os.name == "nt" else "npm"
    run(sys.executable, "-m", "tools.contracts.generate", "--check")
    run("uv", "lock", "--check", "--offline")
    run(
        npm,
        "ci",
        "--dry-run",
        "--offline",
        "--ignore-scripts",
        "--no-audit",
        cwd=ROOT / "web",
    )
    run(npm, "ls", "--all", cwd=ROOT / "web")
    for module, arguments in (
        ("ruff", ("format", "--check", ".")),
        ("ruff", ("check", ".")),
        ("mypy", ("app", "tools/ci", "tests")),
    ):
        run(sys.executable, "-m", module, *arguments)
    run(npm, "run", "format:check", cwd=ROOT / "web")
    run(npm, "run", "typecheck", cwd=ROOT / "web")


def test_components(selected: set[str], *, regression: bool) -> None:
    if not selected:
        raise CheckError("No components selected")
    for component in sorted(selected):
        run(sys.executable, "-m", "tools.ci.pytest_job", str(PYTHON_TESTS / component))
    files = set()
    for component in sorted(selected):
        web_directory = WEB_TEST_DIRECTORIES.get(component)
        if web_directory is not None:
            files.update(web_test_files(WEB_TESTS / web_directory))
    if regression:
        if any(
            not path.is_relative_to(ROOT / PYTHON_TESTS)
            for pattern in ("test_*.py", "*_test.py")
            for path in (ROOT / "tests").rglob(pattern)
        ):
            run(
                sys.executable,
                "-m",
                "tools.ci.pytest_job",
                "tests",
                "--ignore",
                str(PYTHON_TESTS),
            )
        files.update(web_test_files(WEB_TESTS))
    if files:
        run("node", "tools/ci/web-test.mjs", *sorted(files))


def web_test_files(directory: Path) -> set[str]:
    files = {
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / directory).rglob("*.test.ts")
    }
    if not files:
        raise CheckError(f"No web tests collected in {directory}")
    return files


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.ci")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check")
    check.add_argument("--suite", choices=SUITES, required=True)
    check.add_argument("--component")
    check.add_argument("--base")
    options = parser.parse_args()
    suite = options.suite
    if (options.component is not None) != (suite == "focused"):
        parser.error(
            "--component is required for focused and forbidden for other suites"
        )
    if (options.base is not None) != (suite == "impacted"):
        parser.error("--base is required for impacted and forbidden for other suites")

    try:
        if suite == "static":
            static()
        elif suite in ("integration", "browser"):
            job = SERVICE_JOBS.get(suite)
            if not job:
                raise CheckError(
                    f"{suite} suite unavailable: no service job registered"
                )
            run(*job)
        else:
            available = components()
            if suite == "focused":
                if options.component not in available:
                    raise CheckError(f"Unknown component: {options.component}")
                selected = {options.component}
            elif suite == "impacted":
                selected = impacted(options.base, available)
            else:
                selected = available
            test_components(selected, regression=suite == "regression")
    except (CheckError, OSError, UnicodeError) as error:
        print(f"Check failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
