"""The translator to ERPNext, against a stand-in that knows only what it is told."""

from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest

from app.finance.expenses import erpnext
from app.finance.expenses.erpnext import ErpNext, Settings
from tests.doubles.erpnext import Erp

SETTINGS = Settings(
    url="https://erp.example",
    company="Example Dialysis",
    currency="INR",
    decimals=2,
    expense_accounts={"maintenance": "Repairs - ED"},
    credit_account="Creditors - ED",
    cost_center="Main - ED",
    timezone="Asia/Kolkata",
)
LINE = {
    "kind": "expense",
    "category": "maintenance",
    "source_ref": "BILL-7",
    "amount_minor": 123456,
    "currency": "INR",
    "evidence_ref": "EV-1",
    "reverses": None,
}


def client(erp: Erp, settings: Settings = SETTINGS) -> httpx.Client:
    inner = httpx.MockTransport(erp)
    return httpx.Client(
        base_url="http://ledger", transport=ErpNext(settings, "key:secret", inner)
    )


def send(erp: Erp, key: str, **change: object) -> httpx.Response:
    with client(erp) as ledger:
        return ledger.post(
            "/lines", headers={"Idempotency-Key": key}, json={**LINE, **change}
        )


def test_a_bill_becomes_one_balanced_draft_that_an_accountant_decides() -> None:
    erp, key = Erp(), str(uuid4())
    for _ in range(2):
        answer = send(erp, key).json()
        assert answer == {"status": "delayed", "receiver_ref": "ACC-JV-1"}
    (entry,) = erp.entries
    assert entry["company"] == "Example Dialysis" and "submit" not in str(entry)
    assert [
        (a["account"], a["debit_in_account_currency"], a["credit_in_account_currency"])
        for a in entry["accounts"]
    ] == [("Repairs - ED", 1234.56, 0), ("Creditors - ED", 0, 1234.56)]
    entry["docstatus"] = 1
    assert send(erp, key).json()["status"] == "accepted"
    entry["docstatus"] = 2
    assert send(erp, key).json()["status"] == "rejected"
    assert len(erp.entries) == 1


def test_a_lost_answer_does_not_make_a_second_entry() -> None:
    erp, key = Erp(), str(uuid4())
    erp.lose = True
    with pytest.raises(httpx.ReadTimeout):
        send(erp, key)
    erp.lose = False
    assert send(erp, key).json()["receiver_ref"] == "ACC-JV-1"
    assert len(erp.entries) == 1


def test_a_reversal_swaps_the_sides_and_names_the_original() -> None:
    erp, first, second = Erp(), str(uuid4()), str(uuid4())
    change = {"kind": "reversal", "amount_minor": -123456, "reverses": first}
    # The original has to be in the books before anything can take it back.
    assert send(erp, second, **change).status_code == 503
    send(erp, first)
    assert send(erp, second, **change).status_code == 503
    erp.entries[0]["docstatus"] = 1
    assert send(erp, second, **change).json()["status"] == "delayed"
    entry = erp.entries[1]
    assert entry["reversal_of"] == "ACC-JV-1"
    assert [
        (a["account"], a["debit_in_account_currency"], a["credit_in_account_currency"])
        for a in entry["accounts"]
    ] == [("Repairs - ED", 0, 1234.56), ("Creditors - ED", 1234.56, 0)]


def test_a_currency_without_small_units_keeps_its_amount() -> None:
    erp = Erp()
    yen = SETTINGS.model_copy(update={"currency": "JPY", "decimals": 0})
    line = {**LINE, "currency": "JPY", "amount_minor": 500}
    with client(erp, yen) as ledger:
        ledger.post("/lines", headers={"Idempotency-Key": "one"}, json=line)
    assert erp.entries[0]["accounts"][0]["debit_in_account_currency"] == 500


@pytest.mark.parametrize(
    "change", [{"currency": "USD"}, {"category": "travel"}, {"kind": "payment"}]
)
def test_what_nobody_set_up_is_not_sent(change: dict[str, str]) -> None:
    erp = Erp()
    assert send(erp, str(uuid4()), **change).status_code == 422
    assert erp.entries == []


def test_a_refusal_or_another_amount_is_never_called_accepted() -> None:
    erp, key = Erp(), str(uuid4())
    erp.refuse = True
    assert send(erp, key).status_code == 502
    erp.refuse = False
    send(erp, key)
    erp.entries[0]["docstatus"] = 1
    assert send(erp, key, amount_minor=1).status_code == 409


def test_the_day_is_the_one_at_the_company(monkeypatch: pytest.MonkeyPatch) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz: object = None) -> datetime:  # type: ignore[override]
            return datetime(2026, 3, 31, 19, 0, tzinfo=UTC).astimezone(tz)  # type: ignore[arg-type]

    monkeypatch.setattr(erpnext, "datetime", Clock)
    erp = Erp()
    send(erp, str(uuid4()))
    # Half past midnight there, and already the next year of the books.
    assert erp.entries[0]["posting_date"] == "2026-04-01"
    with pytest.raises(ValueError, match="timezone"):
        Settings.model_validate({**SETTINGS.model_dump(), "timezone": "India"})


def test_the_connection_has_to_be_encrypted() -> None:
    with pytest.raises(ValueError, match="https"):
        Settings.model_validate({**SETTINGS.model_dump(), "url": "http://erp.example"})
