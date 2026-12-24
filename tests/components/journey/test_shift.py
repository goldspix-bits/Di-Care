"""The shift's own data must be valid before a service ever sees it."""

import importlib.util
from datetime import date
from pathlib import Path
from types import ModuleType

from app.identity.scope import Scope


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        f"journey_{name}", Path(__file__).with_name(f"{name}.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_expected_stock_adds_up_and_matches_the_outcomes() -> None:
    totals = load("totals")
    for lot, received, issued, used, wasted, left in totals.STOCK:
        parts = [float(n) for n in (received, issued, used, wasted)]
        assert sum(parts) == float(left), lot
    first = [row for row in totals.OUTCOMES if row[4] == "FIRST"]
    discarded = [row for row in totals.SERIALS if row[1] == "DISCARDED"]
    dialyzers = next(row for row in totals.STOCK if row[0] == "LOT-DZ")
    assert float(dialyzers[2]) == -len(first)
    assert float(dialyzers[4]) == -len(discarded)


def test_application_login_cannot_write_reference_data() -> None:
    seed = load("seed")
    writes = [
        line
        for line in " ".join(seed.RUNTIME_GRANTS.split()).split(";")
        if "INSERT" in line or "UPDATE" in line
    ]
    for table in ("stock_lot", "kit_recipe", "service_rate", "assignment", "site,"):
        assert not any(table in line for line in writes), table
    assert isinstance(seed.STORE, Scope)
    assert seed.roster(date(2026, 1, 5)).count(b"\n") == 7
