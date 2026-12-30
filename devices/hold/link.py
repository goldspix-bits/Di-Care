"""Exchange holds, contact and queued events with the server.

The HTTP client is signed in as the person who uses the device.

Only the device designated for a loop records its readings and calls `report`.
Every other screen calls `look`. No answer means no start.
"""

from collections.abc import Callable
from datetime import datetime
from time import monotonic
from typing import Any
from uuid import UUID

import httpx

from devices.hold.store import Answer, Event, Hold, Store

MOST_HOLDS = 50  # As the server allows in one report.
LOOK_SECONDS = 10.0
FINAL = ("accepted", "contested", "quarantined", "conflict")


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
        """Send again with the same key until the server confirms this hold.

        The server refuses it if the person is signed in to another centre. A hold
        without its reader stays here, and so its loop stays blocked. Otherwise the
        reader could release it.
        """
        centre = self._store.centre
        if centre is None or hold.recorded_by is None:
            return
        entity = centre.entity_id
        given: dict[str, Any] = {
            "centre": {
                "operator_id": str(centre.operator_id),
                "site_id": str(centre.site_id),
                "entity_id": str(entity) if entity else None,
            },
            "recorded_by": str(hold.recorded_by),
        }
        if hold.also_recorded_by is not None:
            given["also_recorded_by"] = str(hold.also_recorded_by)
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
                **given,
            },
        )
        if isinstance(body, dict) and body.get("hold_id") == str(hold.hold_id):
            self._store.accept(hold.hold_id)

    def _contact(
        self, loop_id: UUID, shown: tuple[UUID, ...], last_contact: str | None
    ) -> Any:
        given = {} if last_contact is None else {"last_contact": last_contact}
        return self._json(
            "POST",
            f"loops/{loop_id}/contact",
            json={
                "device_id": str(self._store.device_id),
                "sequence": self._store.next_contact(),
                "pending": self._store.pending(loop_id),
                "holds": [str(hold) for hold in shown],
                "proof": self._store.proof,
                **given,
            },
        )

    def report(self, loop_id: UUID) -> Answer | None:
        """Send waiting holds, then renew contact and learn about releases.

        The first report asks for the server's time. The second one repeats it, and
        counts again what waits. So the server knows how old that count can be.
        """
        for hold in self._store.unpublished():
            self._publish(hold)
        shown = self._store.shown_holds(loop_id)[:MOST_HOLDS]
        first = self._contact(loop_id, shown, None)
        if not isinstance(first, dict) or not isinstance(first.get("contact_at"), str):
            return None
        asked = self._clock()
        body = self._contact(loop_id, shown, first["contact_at"])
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

    def _send(self, recorded_by: UUID, events: tuple[Event, ...]) -> int:
        """Settle what the server answered. Returns the HTTP status, or 0."""
        try:
            response = self._http.request(
                "POST",
                f"/api/v1/devices/{self._store.device_id}/sync",
                json={
                    "events": [
                        {
                            "sequence": event.sequence,
                            "event_id": str(event.event_id),
                            "recorded_by": str(recorded_by),
                            "body": event.body,
                        }
                        for event in events
                    ],
                    "proof": self._store.proof,
                },
            )
            if response.status_code != 200:
                return response.status_code
            sent = {(event.sequence, str(event.event_id)) for event in events}
            answers = [
                (UUID(row["event_id"]), row["status"], row["reason"])
                for row in response.json()["results"]
                if (row["sequence"], row["event_id"]) in sent and row["status"] in FINAL
            ]
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return 0
        for answer in answers:
            self._store.settle(*answer)
        return 200

    def sync(self, recorded_by: UUID, now: datetime) -> None:
        """Send what this person recorded, until nothing is due or no answer comes."""
        while events := self._store.waiting(recorded_by, now):
            status = self._send(recorded_by, events)
            if status == 422:
                # The server cannot read one of them. Find it, and send the others.
                for event in events:
                    status = self._send(recorded_by, (event,))
                    if status == 422:
                        self._store.settle(event.event_id, "rejected", None)
                    elif status != 200:
                        break
            # This skips everything that was settled.
            self._store.postpone(events, now)
            if status not in (200, 422):
                return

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
