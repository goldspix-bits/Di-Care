"""The stand-in for the ledger must misbehave exactly as the drill expects."""

import importlib.util
from pathlib import Path
from types import ModuleType

import httpx
import pytest


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "expense_drill", Path(__file__).with_name("verify_http.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


drill = load()
LINE = {"amount_minor": 5, "currency": "INR"}


def send(address: str, key: str = "one", **change: object) -> httpx.Response:
    return httpx.post(
        address + "/lines", json={**LINE, **change}, headers={"Idempotency-Key": key},
        timeout=1, trust_env=False,
    )  # fmt: skip


def test_a_late_line_appears_after_the_caller_has_gone() -> None:
    ledger = drill.Ledger("late")
    with ledger.open() as address:
        with pytest.raises(httpx.ReadTimeout):
            send(address)
        assert ledger.journal == []
        ledger.release.set()
        drill.until(lambda: ledger.journal, "never kept")
        assert send(address).json() == {"status": "accepted", "receiver_ref": "LINE-1"}
    assert len(ledger.journal) == 1 and ledger.total() == 5


def test_a_held_line_is_kept_before_its_answer() -> None:
    ledger = drill.Ledger("hold")
    with ledger.open() as address:
        with pytest.raises(httpx.ReadTimeout):
            send(address)
        assert ledger.total() == 5


def test_one_key_never_changes_its_line() -> None:
    ledger = drill.Ledger()
    with ledger.open() as address:
        send(address)
        assert send(address, amount_minor=6).status_code == 409
        assert send(address, "two", amount_minor=-5).json()["receiver_ref"] == "LINE-2"
    assert ledger.total() == 0 and len(ledger.requests) == 3
