"""Put the export lines into ERPNext, as an example of a ledger behind `/lines`.

It is the transport of the client that `export_pending` gets, so nothing else knows
ERPNext. Each line becomes one draft of a journal entry. An accountant submits or
cancels it there, and the next try of the line reads that decision.
"""

import json
from collections import Counter
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.finance.expenses.contracts import Reference

_ENTRY = "/api/resource/Journal Entry"
_KEY = "/api/resource/Custom Field/Journal Entry-di_care_key"
_ONCE = "/api/resource/Property Setter/Journal Entry-di_care_key-set_only_once"
# What a draft, a submitted and a cancelled document mean for the line.
_MEANS = {0: "delayed", 1: "accepted", 2: "rejected"}


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str = Field(pattern=r"^https://[^/?#@]+$")
    company: str = Field(min_length=1)
    # The currency of the company, with its number of decimals. No other is sent.
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    decimals: int = Field(ge=0, le=3)
    # The account of each category, and the one that the bills are owed on.
    expense_accounts: dict[str, str]
    credit_account: str
    cost_center: str
    # Its clock says on which day a draft is made.
    timezone: str

    @field_validator("timezone")
    @classmethod
    def known(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (KeyError, ValueError, OSError):
            raise ValueError("No such timezone") from None
        return value


class _Line(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["expense", "reversal"]
    category: str
    source_ref: str
    amount_minor: int
    currency: str
    evidence_ref: str
    reverses: str | None


class _Posting(BaseModel):
    model_config = ConfigDict(frozen=True)

    account: str
    account_currency: str
    cost_center: str | None
    party_type: str | None = None
    party: str | None = None
    debit_in_account_currency: Decimal
    credit_in_account_currency: Decimal


class _Entry(BaseModel):
    name: Reference
    docstatus: Literal[0, 1, 2]
    company: str
    di_care_key: str | None = None
    reversal_of: str | None = None
    accounts: list[_Posting]


class _Name(BaseModel):
    name: Reference


class _Found(BaseModel):
    data: list[_Name] = Field(max_length=1)


class _Field(BaseModel):
    """The field for the key, as only it is safe."""

    unique: Literal[1]
    no_copy: Literal[1]


class _KeyField(BaseModel):
    data: _Field


class _Rule(BaseModel):
    """With this, ERPNext refuses every change of a key, whatever somebody's role is."""

    value: Literal["1"]


class _Once(BaseModel):
    data: _Rule


class _Read(BaseModel):
    data: _Entry


class ErpNext(httpx.BaseTransport):
    """Every failure is an answer that `export_pending` takes for unknown."""

    def __init__(
        self,
        settings: Settings,
        token: str,
        inner: httpx.BaseTransport | None = None,
        # For each of up to seven requests. The lease of the job has to be longer than
        # all of them together.
        timeout: float = 8,
    ) -> None:
        self.settings = settings
        self._erp = httpx.Client(
            base_url=settings.url,
            headers={"Authorization": f"token {token}"},
            transport=inner,
            timeout=timeout,
            trust_env=False,
        )

    def close(self) -> None:
        self._erp.close()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        key = request.headers.get("Idempotency-Key")
        if (request.method, request.url.path) != ("POST", "/lines") or not key:
            return httpx.Response(404)
        try:
            line = _Line.model_validate_json(request.read())
            amount = self._amount(line)
            wanted = (
                request.headers["Reverses-Ref"]
                if line.kind == "reversal"
                else self._expense(line, amount)
            )
        except (ValidationError, KeyError):
            return httpx.Response(422)
        try:
            known = request.headers.get("Receiver-Ref")
            return self._place(key, known, line, amount, wanted)
        except (ValidationError, ValueError):
            return httpx.Response(502)

    def _place(
        self,
        key: str,
        known: str | None,
        line: _Line,
        amount: Decimal,
        wanted: _Entry | str,
    ) -> httpx.Response:
        # ERPNext has no keys of its own, so look before writing. The field is unique
        # there, so of two tries at the same moment only one can write.
        found = self._find(key)
        if known and (found is None or found.name != known):
            # Somebody deleted the draft, or this is not the ERPNext that answered then.
            # A new entry could be the second one for this bill.
            return httpx.Response(409)
        if isinstance(wanted, str):
            original = self._named(wanted)
            if original is None or (found is None and original.docstatus != 1):
                return httpx.Response(503)
            # The same name can mean something else, for example in another ERPNext.
            if (original.di_care_key, original.company) != (
                line.reverses,
                self.settings.company,
            ) or any(
                one.account_currency != line.currency for one in original.accounts
            ):
                return httpx.Response(409)
            # A cancelled original is out of the books already. Taken back as well, it
            # would count twice.
            if found and found.docstatus != 2 and original.docstatus != 1:
                return httpx.Response(409)
            wanted = _taken_back(original)
        if sum(one.debit_in_account_currency for one in wanted.accounts) != amount:
            return httpx.Response(409)
        if found is None:
            if not self._protected():
                return httpx.Response(503)
            reply = self._erp.post(_ENTRY, json=self._draft(key, line, wanted))
            if reply.status_code != 200:
                return httpx.Response(502)
            found = self._find(key)
            if found is None:
                return httpx.Response(502)
        # An accountant can change a draft. Then it is no longer the approved bill, and
        # only a cancelled one says something about it: it is not in the books.
        if found.docstatus != 2 and _said(found) != _said(wanted):
            return httpx.Response(409)
        return httpx.Response(
            200,
            json={"status": _MEANS[found.docstatus], "receiver_ref": found.name},
        )

    def _find(self, key: str) -> _Entry | None:
        names = _Found.model_validate_json(
            self._get(
                _ENTRY,
                filters=json.dumps([["di_care_key", "=", key]]),
                fields=json.dumps(["name"]),
            )
        ).data
        if not names:
            return None
        entry = self._named(names[0].name)
        if entry is None or (entry.name, entry.di_care_key) != (names[0].name, key):
            raise ValueError("The entry changed between two requests")
        return entry

    def _protected(self) -> bool:
        """Whether ERPNext keeps everybody from changing a key.

        If the answer to a new entry is lost, only its key says that it is there.
        """
        shapes: tuple[tuple[str, type[BaseModel]], ...] = (
            (_KEY, _KeyField),
            (_ONCE, _Once),
        )
        for path, shape in shapes:
            reply = self._erp.get(path)
            if reply.status_code != 200:
                return False
            try:
                shape.model_validate_json(reply.content)
            except ValidationError:
                return False
        return True

    def _named(self, name: str) -> _Entry | None:
        """The whole document, because only that has its lines."""
        reply = self._erp.get(f"{_ENTRY}/{quote(name, safe='')}")
        if reply.status_code == 404:
            return None
        if reply.status_code != 200:
            raise ValueError("No usable answer")
        return _Read.model_validate_json(reply.content).data

    def _get(self, path: str, **params: str) -> bytes:
        reply = self._erp.get(path, params=params)
        if reply.status_code != 200:
            raise ValueError("No usable answer")
        return reply.content

    def _amount(self, line: _Line) -> Decimal:
        if line.currency != self.settings.currency:
            raise KeyError(line.currency)
        return Decimal(abs(line.amount_minor)).scaleb(-self.settings.decimals)

    def _expense(self, line: _Line, amount: Decimal) -> _Entry:
        if line.kind != "expense" or line.reverses:
            raise KeyError(line.kind)
        accounts = (
            (self.settings.expense_accounts[line.category], amount, Decimal(0)),
            (self.settings.credit_account, Decimal(0), amount),
        )
        return _Entry(
            name="new",
            docstatus=0,
            company=self.settings.company,
            accounts=[
                _Posting(
                    account=account,
                    account_currency=line.currency,
                    cost_center=self.settings.cost_center,
                    debit_in_account_currency=debit,
                    credit_in_account_currency=credit,
                )
                for account, debit, credit in accounts
            ],
        )

    def _draft(self, key: str, line: _Line, wanted: _Entry) -> dict[str, Any]:
        entry = {
            "voucher_type": "Journal Entry",
            "company": wanted.company,
            # ERPNext demands a day, and a line has none. The accountant can correct it.
            "posting_date": datetime.now(ZoneInfo(self.settings.timezone))
            .date()
            .isoformat(),
            "user_remark": f"{line.kind} {line.source_ref}, evidence {line.evidence_ref}",
            "accounts": [
                {
                    name: float(value) if isinstance(value, Decimal) else value
                    for name, value in one.model_dump(exclude_none=True).items()
                }
                for one in wanted.accounts
            ],
            "di_care_key": key,
        }
        if wanted.reversal_of:
            entry["reversal_of"] = wanted.reversal_of
        return entry


def _taken_back(original: _Entry) -> _Entry:
    """The same accounts with their sides swapped, whatever is set up by now."""
    return _Entry(
        name="new",
        docstatus=0,
        company=original.company,
        reversal_of=original.name,
        accounts=[
            one.model_copy(
                update={
                    "debit_in_account_currency": one.credit_in_account_currency,
                    "credit_in_account_currency": one.debit_in_account_currency,
                }
            )
            for one in original.accounts
        ],
    )


def _said(entry: _Entry) -> tuple[Any, ...]:
    """What has to stay as it was approved. The order of the lines can change.

    An accountant may name the supplier of a bill, and a reversal keeps that name.
    """
    named = entry.reversal_of or None
    return (
        entry.company,
        named,
        Counter(
            one.model_copy(
                update={
                    "party_type": (named and one.party_type) or None,
                    "party": (named and one.party) or None,
                }
            )
            for one in entry.accounts
        ),
    )
