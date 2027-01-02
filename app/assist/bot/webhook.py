"""Read what WhatsApp's own service would deliver. No route uses this yet.

It only checks the signature and names the messages. `service.receive` decides about
each of them, so a connector can add no rule of its own.
"""

import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any


class NotSigned(Exception):
    """The delivery does not come from the service, or it was changed on its way."""


@dataclass(frozen=True)
class Delivered:
    """`media_id` is null for a message without a picture."""

    message_id: str
    sent_at: datetime
    number: str
    group: bool
    media_id: str | None


def read(secret: str, body: bytes, signature: str | None) -> tuple[Delivered, ...]:
    """The messages of one delivery. `body` has to be exactly what arrived.

    A sender who hides the phone number cannot be enrolled, so that message is left
    out. So are reports about messages that the bot sent itself.
    """
    if not secret:
        raise ValueError("The secret of the app is missing")
    expected = "sha256=" + hmac.new(secret.encode(), body, "sha256").hexdigest()
    if not hmac.compare_digest(expected.encode(), (signature or "").encode()):
        raise NotSigned
    found: Any = json.loads(body)
    return tuple(
        _message(one)
        for entry in found.get("entry", ())
        for change in entry.get("changes", ())
        if change.get("field") == "messages"
        for one in change["value"].get("messages", ())
        if one.get("from")
    )


def _message(one: dict[str, Any]) -> Delivered:
    return Delivered(
        message_id=one["id"],
        sent_at=datetime.fromtimestamp(int(one["timestamp"]), UTC),
        # The service writes the number with and without its plus.
        number="+" + str(one["from"]).lstrip("+"),
        group="group_id" in one,
        media_id=one["image"]["id"] if one.get("type") == "image" else None,
    )
