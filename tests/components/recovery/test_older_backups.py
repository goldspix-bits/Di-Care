"""A backup from an earlier version holds fewer facts. That is no difference."""

import copy
from typing import Any

from tools.recovery.compare import comparable, differences

NOW: dict[str, Any] = {
    "application": {
        "tables": {"public.expense": [2, "aa"]},
        "sequences": {},
        "access": {"policies": [1, "bb"], "views": [1, "cc"]},
        "totals": {
            "sessions": {"A draft": "1"},
            "access_in_force": {"A capture": "1"},
            "expenses_by_currency": {"A approved INR": "10000"},
        },
    }
}


def before() -> dict[str, Any]:
    """As it was saved before views and the clearer totals were recorded."""
    old = copy.deepcopy(NOW)
    part = old["application"]
    del part["access"]["views"]
    part["totals"] = {
        "sessions": {"A draft": "1"},
        "access": {"A capture": "3"},
        "expenses": {"A approved": "20000"},
    }
    return old


def test_facts_that_an_older_backup_lacks_are_named_and_not_compared() -> None:
    expected, found, skipped = comparable(before(), NOW)
    assert differences(expected, found) == []
    assert skipped == [
        "application.access.views",
        "application.totals.access_in_force",
        "application.totals.expenses_by_currency",
    ]
    assert comparable(NOW, NOW) == (NOW, NOW, [])


def test_everything_that_both_hold_is_still_compared() -> None:
    old = before()
    old["application"]["tables"]["public.site"] = [1, "dd"]
    old["application"]["access"]["policies"] = [1, "ee"]
    old["application"]["totals"]["sessions"] = {"A draft": "2"}
    old["application"]["totals"]["unheard_of"] = {}
    now = copy.deepcopy(NOW)
    now["application"]["tables"]["public.new"] = [1, "ff"]
    expected, found, _ = comparable(old, now)
    assert differences(expected, found) == [
        "application.access.policies",
        "application.tables.public.new",
        "application.tables.public.site",
        "application.totals.sessions.A draft",
        "application.totals.unheard_of",
    ]
