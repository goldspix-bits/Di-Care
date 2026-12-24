"""Refusals that must happen before a restore touches its destination."""

import copy
from pathlib import Path
from typing import Any

import pytest

from tools.recovery.compare import differences
from tools.recovery.stack import Refusal, check_destination, check_manifest

ROLE = {
    "name": "runtime",
    "login": True,
    "inherit": True,
    "superuser": False,
    "bypassrls": False,
    "createrole": False,
    "createdb": False,
    "member_of": [],
}
MANIFEST: dict[str, Any] = {
    "server": "111",
    "roles": [ROLE],
    "secrets": ["runtime", "signing"],
}
SECRETS = {"runtime": "synthetic", "signing": "synthetic"}


def test_a_complete_request_passes() -> None:
    check_manifest(MANIFEST, SECRETS)
    check_destination(MANIFEST, server="222", services=["postgres"], tables=0)


@pytest.mark.parametrize("missing", ["runtime", "signing"])
@pytest.mark.parametrize("value", [None, ""])
def test_a_missing_secret_stops_the_restore(missing: str, value: str | None) -> None:
    given = {k: v for k, v in SECRETS.items() if k != missing}
    if value is not None:
        given[missing] = value
    with pytest.raises(Refusal, match=missing):
        check_manifest(MANIFEST, given)


@pytest.mark.parametrize("power", ["superuser", "bypassrls", "createrole"])
def test_a_login_that_can_ignore_access_rules_is_refused(power: str) -> None:
    with pytest.raises(Refusal, match="runtime"):
        check_manifest({**MANIFEST, "roles": [{**ROLE, power: True}]}, SECRETS)


def test_only_an_empty_other_server_can_be_the_destination() -> None:
    changes: list[dict[str, Any]] = [
        {"server": "111"},
        {"tables": 1},
        {"services": ["postgres", "api"]},
        {"services": []},
    ]
    for change in changes:
        given: dict[str, Any] = {
            "server": "222",
            "services": ["postgres"],
            "tables": 0,
            **change,
        }
        with pytest.raises(Refusal):
            check_destination(MANIFEST, **given)


def test_every_difference_is_named() -> None:
    facts: dict[str, Any] = {
        "application": {
            "tables": {"public.audit": [3, "aa"], "public.site": [1, "bb"]},
            "sequences": {"public.audit_id": 9},
            "access": {"policies": "cc"},
        }
    }
    assert differences(facts, copy.deepcopy(facts)) == []
    other = copy.deepcopy(facts)
    other["application"]["tables"]["public.audit"] = [3, "ab"]
    del other["application"]["tables"]["public.site"]
    other["application"]["sequences"]["public.audit_id"] = 8
    other["application"]["access"]["grants"] = "new"
    assert differences(facts, other) == [
        "application.access.grants",
        "application.sequences.public.audit_id",
        "application.tables.public.audit",
        "application.tables.public.site",
    ]
    assert differences(facts, {}) != []


def test_a_rehearsal_has_no_way_out() -> None:
    root = Path(__file__).resolve().parents[3]
    text = (root / "compose.isolated.yaml").read_text(encoding="utf-8")
    assert "networks:\n  default:\n    internal: true\n" in text
    # Every service that opens a port gives it up here, so none joins another network.
    services = (root / "compose.yaml").read_text(encoding="utf-8")
    assert services.count("    ports:\n") == text.count("    ports: !reset []\n") == 2
    assert "networks:" not in services
