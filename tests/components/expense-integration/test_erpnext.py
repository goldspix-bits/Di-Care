"""The translator to ERPNext, against a stand-in that knows only what it is told."""

from datetime import UTC, datetime
from inspect import signature
from uuid import uuid4

import httpx
import pytest

from app.finance.expenses import erpnext
from app.finance.expenses.erpnext import ErpNext, Settings
from app.finance.expenses.exporter import export_pending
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
    headers = {"Idempotency-Key": key}
    if "reverses" in change:
        # The job knows how the ledger called the original.
        headers["Reverses-Ref"] = "ACC-JV-1"
    with client(erp) as ledger:
        return ledger.post("/lines", headers=headers, json={**LINE, **change})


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


@pytest.mark.parametrize(
    "change",
    [
        {"account": "Travel - ED"},
        {"cost_center": "Second - ED"},
        {"account_currency": "USD"},
        {"debit_in_account_currency": 0, "credit_in_account_currency": 1234.56},
    ],
)
def test_an_entry_that_was_changed_is_not_the_approved_bill(
    change: dict[str, object],
) -> None:
    erp, key = Erp(), str(uuid4())
    send(erp, key)
    (entry,) = erp.entries
    entry["accounts"][0] |= change
    # Even if both sides were swapped, and the total stayed as it was.
    if "debit_in_account_currency" in change:
        entry["accounts"][1] |= {
            "debit_in_account_currency": 1234.56,
            "credit_in_account_currency": 0,
        }
    entry["docstatus"] = 1
    assert send(erp, key).status_code == 409
    # It is not in the books any more.
    entry["docstatus"] = 2
    assert send(erp, key).json()["status"] == "rejected"


def test_an_entry_of_another_company_or_with_one_more_line_is_not_accepted() -> None:
    erp, key = Erp(), str(uuid4())
    send(erp, key)
    (entry,) = erp.entries
    entry["docstatus"] = 1
    entry["company"] = "Another Company"
    assert send(erp, key).status_code == 409
    entry["company"] = "Example Dialysis"
    entry["accounts"].append({**entry["accounts"][0], "debit_in_account_currency": 0})
    assert send(erp, key).status_code == 409
    entry["accounts"].pop()
    # What the accountant may change, and the order, say nothing about the bill.
    entry["accounts"].reverse()
    entry["posting_date"] = "2026-11-30"
    assert send(erp, key).json()["status"] == "accepted"


def test_a_reversal_takes_back_what_was_posted_whatever_is_set_up_now() -> None:
    erp, first, second = Erp(), str(uuid4()), str(uuid4())
    send(erp, first)
    erp.entries[0]["docstatus"] = 1
    now = SETTINGS.model_copy(
        update={
            "expense_accounts": {"maintenance": "Upkeep - ED"},
            "credit_account": "Accrued - ED",
            "cost_center": "Second - ED",
        }
    )
    change = {"kind": "reversal", "amount_minor": -123456, "reverses": first}

    def back(**other: object) -> httpx.Response:
        with client(erp, now) as ledger:
            return ledger.post(
                "/lines",
                headers={"Idempotency-Key": second, "Reverses-Ref": "ACC-JV-1"},
                json={**LINE, **change, **other},
            )

    assert back(amount_minor=-1).status_code == 409 and len(erp.entries) == 1
    assert back().json()["status"] == "delayed"
    taken = erp.entries[1]
    assert [(a["account"], a["cost_center"]) for a in taken["accounts"]] == [
        ("Repairs - ED", "Main - ED"),
        ("Creditors - ED", "Main - ED"),
    ]
    taken["docstatus"] = 1
    assert back().json()["status"] == "accepted"
    taken["reversal_of"] = None
    assert back().status_code == 409


def test_an_entry_with_a_known_name_and_another_key_is_not_taken() -> None:
    erp, key = Erp(), str(uuid4())
    name = send(erp, key).json()["receiver_ref"]

    def again() -> httpx.Response:
        with client(erp) as ledger:
            headers = {"Idempotency-Key": key, "Receiver-Ref": name}
            return ledger.post("/lines", headers=headers, json=LINE)

    # Another ERPNext can have the same name for the same amount of somebody else.
    for other in (str(uuid4()), None):
        erp.entries[0] |= {"di_care_key": other, "docstatus": 1}
        assert again().status_code == 409 and len(erp.entries) == 1
    # Nor is another entry that has the key, while the first one is still there.
    erp.entries.append({**erp.entries[0], "name": "ACC-JV-9", "di_care_key": key})
    assert again().status_code == 409
    # Nobody can tell a deleted draft from another ERPNext, so nothing new is written.
    kept, erp.entries = erp.entries[0] | {"di_care_key": key}, []
    assert again().status_code == 409 and erp.entries == []
    # It goes on when somebody restores the draft.
    erp.entries = [kept]
    assert again().json() == {"status": "accepted", "receiver_ref": name}


def test_a_reversal_does_not_count_when_the_original_was_cancelled() -> None:
    erp, first, second = Erp(), str(uuid4()), str(uuid4())
    change = {"kind": "reversal", "amount_minor": -123456, "reverses": first}
    send(erp, first)
    erp.entries[0]["docstatus"] = 1
    assert send(erp, second, **change).json()["status"] == "delayed"
    # The cancellation took the bill out of the books already.
    erp.entries[0]["docstatus"] = 2
    for status in (0, 1):
        erp.entries[1]["docstatus"] = status
        assert send(erp, second, **change).status_code == 409
    erp.entries[1]["docstatus"] = 2
    assert send(erp, second, **change).json()["status"] == "rejected"


@pytest.mark.parametrize(
    ("change", "once"),
    [({"unique": 0}, "1"), ({"no_copy": 0}, "1"), ({}, "0"), ({}, None)],
)
def test_nothing_is_written_while_anybody_could_change_a_key(
    change: dict[str, int], once: str | None
) -> None:
    erp = Erp()
    erp.field |= change
    erp.once = once
    # With a lost answer and a changed key, the next try would write it twice.
    assert send(erp, str(uuid4())).status_code == 503
    assert erp.entries == []


def test_a_reversal_needs_the_very_entry_that_was_accepted() -> None:
    erp, first, second = Erp(), str(uuid4()), str(uuid4())
    send(erp, first)
    erp.entries[0]["docstatus"] = 1
    change = {"kind": "reversal", "amount_minor": -123456, "reverses": first}
    good = {**erp.entries[0], "accounts": list(erp.entries[0]["accounts"])}
    dollars = [{**a, "account_currency": "USD"} for a in good["accounts"]]
    # Another installation can have the same name for something else.
    for other in (
        {"di_care_key": str(uuid4())},
        {"di_care_key": None},
        {"company": "Another Company"},
        {"accounts": dollars},
    ):
        erp.entries[0] = {**good, **other}
        assert send(erp, second, **change).status_code == 409, other
        assert len(erp.entries) == 1
    erp.entries[0] = good
    # Without the name, nobody knows what to take back.
    with client(erp) as ledger:
        headers = {"Idempotency-Key": second}
        reply = ledger.post("/lines", headers=headers, json={**LINE, **change})
    assert reply.status_code == 422 and len(erp.entries) == 1
    assert send(erp, second, **change).json()["status"] == "delayed"
    assert erp.entries[1]["reversal_of"] == "ACC-JV-1"


def test_a_reversal_is_for_the_same_supplier() -> None:
    erp, first, second = Erp(), str(uuid4()), str(uuid4())
    send(erp, first)
    # The accountant may name the supplier of the bill.
    erp.entries[0]["accounts"][1] |= {"party_type": "Supplier", "party": "A"}
    erp.entries[0]["docstatus"] = 1
    assert send(erp, first).json()["status"] == "accepted"
    change = {"kind": "reversal", "amount_minor": -123456, "reverses": first}
    send(erp, second, **change)
    taken = erp.entries[1]
    assert [a.get("party") for a in taken["accounts"]] == [None, "A"]
    assert taken["accounts"][1]["party_type"] == "Supplier"
    taken["docstatus"] = 1
    taken["accounts"][1]["party"] = "B"
    assert send(erp, second, **change).status_code == 409
    taken["accounts"][1]["party"] = "A"
    assert send(erp, second, **change).json()["status"] == "accepted"


def test_the_entry_that_is_read_is_the_one_that_was_found() -> None:
    erp, key = Erp(), str(uuid4())
    send(erp, key)
    (entry,) = erp.entries

    class Reused(Erp):
        """Between two requests, the name goes to another entry."""

        def __call__(self, request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/ACC-JV-1"):
                other = {**entry, "di_care_key": str(uuid4()), "docstatus": status}
                return httpx.Response(200, json={"data": other})
            return super().__call__(request)

    for status in (1, 2):
        reused = Reused()
        reused.entries = [entry]
        assert send(reused, key).status_code == 502


def test_a_slow_ledger_answers_before_another_worker_may_start() -> None:
    erp, waits = Erp(), []

    class Slow(Erp):
        def __call__(self, request: httpx.Request) -> httpx.Response:
            waits.append(request.extensions["timeout"]["read"])
            return erp(request)

    first = str(uuid4())
    send(erp, first)
    erp.entries[0]["docstatus"] = 1
    change = {"kind": "reversal", "amount_minor": -123456, "reverses": first}
    assert send(Slow(), str(uuid4()), **change).json()["status"] == "delayed"
    # That is the longest way. The job lends the line to a worker for so long.
    lease = signature(export_pending).parameters["seconds"].default
    assert len(waits) == 7 and sum(waits) < lease
