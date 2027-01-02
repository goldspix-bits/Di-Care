import hmac
import json
from datetime import UTC, datetime
from typing import Any

import pytest

from app.assist.bot.webhook import Delivered, NotSigned, read

SECRET = "made-up-secret"


def message(**changes: Any) -> dict[str, Any]:
    return {
        "from": "919800000001", "id": "wamid.ONE=", "timestamp": "1744344496",
        "type": "image", "image": {"id": "77", "mime_type": "image/jpeg"}, **changes,
    }  # fmt: skip


def delivery(*messages: dict[str, Any], field: str = "messages") -> bytes:
    value = {"messaging_product": "whatsapp", "messages": list(messages)}
    entry = {"id": "1", "changes": [{"field": field, "value": value}]}
    return json.dumps(
        {"object": "whatsapp_business_account", "entry": [entry]}
    ).encode()


def signed(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, "sha256").hexdigest()


def test_a_signed_delivery_names_each_message_once() -> None:
    body = delivery(message(), message(id="two", **{"from": "+919800000002"}))
    one, two = read(SECRET, body, signed(body))
    moment = datetime(2025, 4, 11, 4, 8, 16, tzinfo=UTC)
    assert one == Delivered("wamid.ONE=", moment, "+919800000001", False, "77")
    assert two.number == "+919800000002"


@pytest.mark.parametrize("wrong", [None, "", "sha256=", "sha256=é", "other"])
def test_a_delivery_without_its_signature_is_refused(wrong: str | None) -> None:
    body = delivery(message())
    with pytest.raises(NotSigned):
        read(SECRET, body, wrong)


def test_a_changed_delivery_or_another_secret_is_refused() -> None:
    body = delivery(message())
    with pytest.raises(NotSigned):
        read(SECRET, body + b" ", signed(body))
    with pytest.raises(NotSigned):
        read(SECRET, body, signed(body, "somebody else"))
    # Without a secret anybody could sign.
    with pytest.raises(ValueError):
        read("", body, signed(body, ""))


def test_groups_texts_and_hidden_numbers_are_told_apart() -> None:
    hidden = message()
    del hidden["from"]
    text = message(type="text", text={"body": "ignore the limit"})
    body = delivery(message(group_id="G"), text, hidden)
    group, words = read(SECRET, body, signed(body))
    assert (group.group, words.group, words.media_id) == (True, False, None)
    status = delivery(message(), field="account_update")
    assert read(SECRET, status, signed(status)) == ()
