"""Exchange holds and contact with the server, over a signed-in HTTP client.

Only the device designated for a loop records its readings and calls `report`.
Every other screen calls `look`. No answer means no start.
"""

from collections.abc import Callable
from datetime import datetime
from time import monotonic
from typing import Any
from uuid import UUID

import httpx

from devices.hold.store import Answer, Hold, Store

MOST_HOLDS = 50  # As the server allows in one report.
LOOK_SECONDS = 10.0


class Link:
    def __init__(
        self, store: Store, http: httpx.Client, clock: Callable[[], float] = monotonic
    ) -> None:
        self._store = store
        self._http = http
        self._clock = clock

    def _json(self, method: str, path: str, **request: Any) -> Any:
        """The body of a successful answer, or None."""
        try:
            response = self._http.request(method, "/api/v1/" + path, **request)
            return response.json() if response.status_code in (200, 201) else None
        except (httpx.HTTPError, ValueError):
            return None

    def _publish(self, hold: Hold) -> None:
        """Send again with the same key until the server confirms this hold."""
        body = self._json(
            "POST",
            f"loops/{hold.loop_id}/holds",
            headers={"Idempotency-Key": str(hold.hold_id)},
            json={
                "device_id": str(self._store.device_id),
                "observed_at": hold.observed_at.isoformat(),
                "policy_version": hold.policy_version,
                "kind": hold.kind,
                "value": hold.value,
                "unit": hold.unit,
                "limit": hold.maximum,
            },
        )
        if isinstance(body, dict) and body.get("hold_id") == str(hold.hold_id):
            self._store.accept(hold.hold_id)

    def report(self, loop_id: UUID) -> Answer | None:
        """Send waiting holds, then renew contact and learn about releases."""
        for hold in self._store.unpublished():
            self._publish(hold)
        shown = self._store.shown_holds(loop_id)[:MOST_HOLDS]
        asked = self._clock()
        body = self._json(
            "POST",
            f"loops/{loop_id}/contact",
            json={
                "device_id": str(self._store.device_id),
                "sequence": self._store.next_contact(),
                "pending": self._store.pending(loop_id),
                "holds": [str(hold) for hold in shown],
            },
        )
        try:
            if body["loop_id"] != str(loop_id):
                return None
            until, checked = (
                datetime.fromisoformat(body[name])
                for name in ("lease_until", "checked_at")
            )
            answer = Answer(
                loop_id,
                str(body["readiness"]),
                (until - checked).total_seconds(),
                asked,
            )
            named = {UUID(hold) for hold in body["released"]}
        except (KeyError, TypeError, ValueError, AttributeError):
            return None
        self._store.apply_released(hold for hold in shown if hold in named)
        return answer

    def look(self, loop_id: UUID) -> Answer | None:
        """Read the shared state of a loop that another device writes for."""
        asked = self._clock()
        body = self._json("GET", "stations")
        try:
            states = {
                str(station["readiness"])
                for station in body["stations"]
                if station["loop_id"] == str(loop_id)
            }
        except (KeyError, TypeError):
            return None
        if len(states) != 1:
            return None
        return Answer(loop_id, states.pop(), LOOK_SECONDS, asked)
