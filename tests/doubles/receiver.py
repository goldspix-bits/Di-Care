"""A stand-in for the ledger that receives expenses. It never moves money."""

from dataclasses import dataclass, field
from typing import Any

import httpx


@dataclass
class Receiver:
    """Keeps one line for each key. `script` says how it behaves, step by step.

    `accept` and `reject` answer. `delay` answers that it has not decided yet.
    `drop` accepts, and then the connection breaks before its answer arrives.
    `fail` is an error, whatever it says, and `nameless` an answer without a reference.
    """

    script: list[str] = field(default_factory=list)
    lines: dict[str, dict[str, Any]] = field(default_factory=dict)
    requests: list[dict[str, Any]] = field(default_factory=list)

    def handle(self, request: httpx.Request) -> httpx.Response:
        key = request.headers["Idempotency-Key"]
        body = dict(httpx.Response(200, content=request.content).json())
        self.requests.append({"key": key, **body})
        kept = self.lines.get(key)
        if kept is not None and kept["body"] != body:
            return httpx.Response(409, json={"code": "changed"})
        step = self.script.pop(0) if self.script else "accept"
        if step == "fail":
            return httpx.Response(
                500, json={"status": "accepted", "receiver_ref": "ERROR-1"}
            )
        if step == "nameless":
            return httpx.Response(200, json={"status": "accepted"})
        if kept is None and step == "delay":
            return httpx.Response(202, json={"status": "delayed"})
        if kept is None:
            status = "rejected" if step == "reject" else "accepted"
            kept = self.lines[key] = {
                "body": body,
                "status": status,
                "receiver_ref": f"LEDGER-{len(self.lines) + 1}",
            }
        if step == "drop":
            raise httpx.ReadTimeout("The answer was lost", request=request)
        return httpx.Response(
            200, json={k: kept[k] for k in ("status", "receiver_ref")}
        )

    def client(self) -> httpx.Client:
        return httpx.Client(
            base_url="https://ledger.test", transport=httpx.MockTransport(self.handle)
        )
