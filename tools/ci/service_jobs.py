"""Commands for service-backed suites, executed from the repository root."""

import sys

SERVICE_JOBS = {
    "browser": (sys.executable, "-m", "tools.ci.services.browser"),
    "integration": (sys.executable, "-m", "tools.ci.services.environment"),
}
