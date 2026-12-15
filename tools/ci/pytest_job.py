import sys

import pytest


class RequirePassingTests:
    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        if exitstatus != pytest.ExitCode.OK:
            return
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        if (
            reporter is None
            or not reporter.stats.get("passed")
            or any(
                reporter.stats.get(outcome)
                for outcome in ("skipped", "xfailed", "xpassed")
            )
        ):
            print("Python tests must all run and pass.", file=sys.stderr)
            session.exitstatus = pytest.ExitCode.TESTS_FAILED


if __name__ == "__main__":
    sys.exit(pytest.main(sys.argv[1:], plugins=[RequirePassingTests()]))
