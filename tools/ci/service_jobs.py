"""Commands for service-backed suites, executed from the repository root."""

import sys

SERVICE_JOBS = {
    "integration": (sys.executable, "-m", "tools.ci.services.environment"),
}
