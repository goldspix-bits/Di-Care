"""Put the export lines into ERPNext, as an example of a ledger behind `/lines`.

It is the transport of the client that `export_pending` gets, so nothing else knows
ERPNext. Each line becomes one draft of a journal entry. An accountant submits or
cancels it there, and the next try of the line reads that decision.
"""

import json
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.finance.expenses.contracts import Reference

_ENTRY = "/api/resource/Journal Entry"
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


class _Entry(BaseModel):
    name: Reference
    docstatus: Literal[0, 1, 2]
    total_debit: Decimal


class _Found(BaseModel):
    data: list[_Entry] = Field(max_length=1)


class ErpNext(httpx.BaseTransport):
    """Every failure is an answer that `export_pending` takes for unknown."""

    def __init__(
        self,
        settings: Settings,
        token: str,
        inner: httpx.BaseTransport | None = None,
        timeout: float = 20,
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
            entry = self._entry(line)
        except (ValidationError, KeyError):
            return httpx.Response(422)
        try:
            return self._place(key, line, entry)
        except (ValidationError, ValueError):
            return httpx.Response(502)

    def _place(self, key: str, line: _Line, entry: dict[str, Any]) -> httpx.Response:
        # ERPNext has no keys of its own, so look before writing. The field is unique
        # there, so of two tries at the same moment only one can write.
        found = self._find(key)
        if found is None:
            if line.reverses is not None:
                original = self._find(line.reverses)
                if original is None or original.docstatus != 1:
                    return httpx.Response(503)
                entry["reversal_of"] = original.name
            reply = self._erp.post(_ENTRY, json=entry | {"di_care_key": key})
            if reply.status_code != 200:
                return httpx.Response(502)
            found = self._find(key)
            if found is None:
                return httpx.Response(502)
        if found.total_debit != self._amount(line):
            return httpx.Response(409)
        return httpx.Response(
            200,
            json={"status": _MEANS[found.docstatus], "receiver_ref": found.name},
        )

    def _find(self, key: str) -> _Entry | None:
        reply = self._erp.get(
            _ENTRY,
            params={
                "filters": json.dumps([["di_care_key", "=", key]]),
                "fields": json.dumps(["name", "docstatus", "total_debit"]),
            },
        )
        if reply.status_code != 200:
            raise ValueError("No usable answer")
        found = _Found.model_validate_json(reply.content).data
        return found[0] if found else None

    def _amount(self, line: _Line) -> Decimal:
        if line.currency != self.settings.currency:
            raise KeyError(line.currency)
        return Decimal(abs(line.amount_minor)).scaleb(-self.settings.decimals)

    def _entry(self, line: _Line) -> dict[str, Any]:
        amount = float(self._amount(line))
        back = line.kind == "reversal"
        accounts = (
            (self.settings.expense_accounts[line.category], not back),
            (self.settings.credit_account, back),
        )
        return {
            "voucher_type": "Journal Entry",
            "company": self.settings.company,
            # ERPNext demands a day, and a line has none. The accountant can correct it.
            "posting_date": datetime.now(ZoneInfo(self.settings.timezone))
            .date()
            .isoformat(),
            "user_remark": f"{line.kind} {line.source_ref}, evidence {line.evidence_ref}",
            "accounts": [
                {
                    "account": account,
                    "account_currency": line.currency,
                    "cost_center": self.settings.cost_center,
                    "debit_in_account_currency": amount if debit else 0,
                    "credit_in_account_currency": 0 if debit else amount,
                }
                for account, debit in accounts
            ],
        }
