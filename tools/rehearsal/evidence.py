"""Decide from what really ran whether each scenario was shown."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from typing import Any

SUITES = ("tests", "integration", "browser")
_PASSED = re.compile(r"^(\S+::\S.*?) PASSED\b", re.MULTILINE)


@dataclass(frozen=True)
class Ran:
    exit: int
    log: str

    def shown(self, suite: str) -> set[str]:
        if suite == "tests":
            return {name.replace("\\", "/") for name in _PASSED.findall(self.log)}
        return {line.strip() for line in self.log.splitlines()}


def validate(scenarios: Mapping[str, Any]) -> None:
    """A scenario without any check would pass by itself."""
    if not scenarios:
        raise ValueError("There are no scenarios")
    for name, scenario in scenarios.items():
        if not scenario["checks"]:
            raise ValueError(f"{name} has no check")
        for check in scenario["checks"]:
            if check["suite"] not in SUITES or not check["shows"].strip():
                raise ValueError(f"{name} has an unusable check")
        for item in scenario["pending"]:
            if not item["needs"].strip() or not item["reason"].strip():
                raise ValueError(f"{name} has an unexplained gap")


def judge(scenarios: Mapping[str, Any], ran: Mapping[str, Ran]) -> dict[str, Any]:
    """`shown` needs a suite that ended well and the evidence in its own output.

    A suite that did not run, failed, or left out the evidence is `missing`. What
    nobody can show yet stays `pending`, with its reason, and is never counted.
    """
    validate(scenarios)
    seen = {name: result.shown(name) for name, result in ran.items()}
    result: dict[str, Any] = {}
    for name, scenario in scenarios.items():
        checks = [
            dict(
                needs=check["needs"],
                suite=check["suite"],
                evidence=check["shows"],
                status="shown"
                if check["suite"] in ran
                and ran[check["suite"]].exit == 0
                and check["shows"] in seen[check["suite"]]
                else "missing",
            )
            for check in scenario["checks"]
        ]
        pending = [dict(item) for item in scenario["pending"]]
        missing = any(check["status"] == "missing" for check in checks)
        result[name] = dict(
            title=scenario["title"],
            status="missing" if missing else "pending" if pending else "shown",
            checks=checks,
            pending=pending,
        )
    return result


def suites(ran: Mapping[str, Ran]) -> dict[str, dict[str, Any]]:
    return {
        name: dict(exit=result.exit, log_sha256=sha256(result.log.encode()).hexdigest())
        for name, result in ran.items()
    }


def overall(judged: Mapping[str, Any]) -> str:
    states = {scenario["status"] for scenario in judged.values()}
    return next(s for s in ("missing", "pending", "shown") if s in states)
