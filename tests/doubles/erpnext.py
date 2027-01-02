"""A stand-in for the journal entries of ERPNext. It holds made-up data only."""

import json
from typing import Any

import httpx

# What a Journal Entry cannot be saved without. None of them has a value of its own.
REQUIRED = {"voucher_type", "company", "posting_date", "accounts"}


class Erp:
    """Keeps journal entries. `lose` loses the answer after keeping the entry."""

    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []
        # How the field for the key is set up. With `once`, ERPNext refuses every change
        # of a key, whoever asks.
        self.field = {"unique": 1, "no_copy": 1}
        self.once: str | None = "1"
        self.made = 0
        self.lose = False
        self.refuse = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = "/api/resource/Journal Entry"
        assert request.headers["authorization"] == "token key:secret"
        if request.url.path == "/api/resource/Custom Field/Journal Entry-di_care_key":
            return httpx.Response(200, json={"data": self.field})
        rule = "/api/resource/Property Setter/Journal Entry-di_care_key-set_only_once"
        if request.url.path == rule:
            if self.once is None:
                return httpx.Response(404, json={"exc_type": "DoesNotExistError"})
            return httpx.Response(200, json={"data": {"value": self.once}})
        if request.method == "GET" and request.url.path != path:
            for one in self.entries:
                if request.url.path == f"{path}/{one['name']}":
                    return httpx.Response(200, json={"data": one})
            return httpx.Response(404, json={"exc_type": "DoesNotExistError"})
        assert request.url.path == path
        if request.method == "GET":
            ((field, sign, key),) = json.loads(request.url.params["filters"])
            assert (field, sign) == ("di_care_key", "=")
            names = json.loads(request.url.params["fields"])
            return httpx.Response(
                200,
                json={
                    "data": [
                        {name: one[name] for name in names}
                        for one in self.entries
                        if one["di_care_key"] == key
                    ]
                },
            )
        entry = json.loads(request.content)
        if (
            self.refuse
            or not REQUIRED <= entry.keys()
            or any(one["di_care_key"] == entry["di_care_key"] for one in self.entries)
        ):
            return httpx.Response(417, json={"exc_type": "ValidationError"})
        self.made += 1
        entry |= {
            "name": f"ACC-JV-{self.made}",
            "docstatus": 0,
            "total_debit": sum(
                a["debit_in_account_currency"] for a in entry["accounts"]
            ),
        }
        self.entries.append(entry)
        if self.lose:
            raise httpx.ReadTimeout("lost")
        return httpx.Response(200, json={"data": entry})
