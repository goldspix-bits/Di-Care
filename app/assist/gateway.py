"""The one door to a reading service.

It gets one picture and answers with proposed fields. It has no tool, no access to
the database and no way to act. Text in a picture is only ever a value.
"""

import json
import struct
import zlib
from dataclasses import dataclass
from typing import Any, Literal, Protocol

Kind = Literal["label", "meter", "receipt", "stock_count", "supplier_document"]
SCHEMA_VERSION = 1
# The only fields that each kind can have. Anything else in an answer spoils it.
FIELDS: dict[Kind, tuple[str, ...]] = {
    "label": ("serial",),
    "meter": ("value", "unit"),
    "receipt": ("source_ref", "supplier", "billed_on", "amount", "currency", "asset"),
    "stock_count": ("lot", "quantity", "unit"),
    "supplier_document": ("document_ref", "supplier", "lot", "expires_on", "quantity"),
}
# Without these, a picture counts as unreadable.
NEEDED: dict[Kind, tuple[str, ...]] = {
    "label": ("serial",),
    "meter": ("value",),
    "receipt": (),
    "stock_count": (),
    "supplier_document": (),
}
MAX_LENGTH = 200


class Unavailable(Exception):
    """No service is set, or it gave no answer. The manual way stays open."""


class Unreadable(Exception):
    """The service could not read this picture, or its answer had another form."""


@dataclass(frozen=True)
class Proposed:
    """`value` is null when the picture does not say. That is never zero."""

    value: str | None
    confidence: float | None


class Reader(Protocol):
    @property
    def model(self) -> str: ...

    def read(self, kind: Kind, content: bytes) -> object:
        """The raw answer. `propose` checks it before anybody sees it."""
        ...


def propose(reader: Reader, kind: Kind, content: bytes) -> dict[str, Proposed]:
    try:
        answer = reader.read(kind, content)
    except (Unavailable, Unreadable):
        raise
    except Exception as error:
        raise Unavailable from error
    if not isinstance(answer, dict) or not set(answer) <= set(FIELDS[kind]):
        raise Unreadable
    found = {}
    for name in FIELDS[kind]:
        given: Any = answer.get(name)
        value, confidence = (
            (given.get("value"), given.get("confidence"))
            if isinstance(given, dict)
            else (given, None)
        )
        if value is not None and not (
            isinstance(value, str)
            and 0 < len(value) <= MAX_LENGTH
            and value.isprintable()
        ):
            raise Unreadable
        if confidence is not None and not (
            isinstance(confidence, int | float) and 0 <= confidence <= 1
        ):
            raise Unreadable
        found[name] = Proposed(value, confidence)
    if any(found[name].value is None for name in NEEDED[kind]):
        raise Unreadable
    return found


class Off:
    """No service. Every picture is entered by hand."""

    model = "none"

    def read(self, kind: Kind, content: bytes) -> object:
        raise Unavailable


MARK = b"di-care-synthetic"


class StandIn:
    """A stand-in for tests and demonstrations. It cannot really read.

    A made-up picture carries its answer in a text chunk of the PNG file. Any other
    picture is unreadable, so real photos never get an invented answer.
    """

    model = "stand-in"

    def read(self, kind: Kind, content: bytes) -> object:
        found = hidden(content)
        if found is None or found.get("kind") != kind:
            raise Unreadable
        if found.get("outage"):
            raise Unavailable
        return found.get("fields")


def hidden(content: bytes) -> dict[str, Any] | None:
    if not content.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    at = 8
    while at + 8 <= len(content):
        size, name = struct.unpack(">I4s", content[at : at + 8])
        body = content[at + 8 : at + 8 + size]
        if name == b"tEXt" and body.startswith(MARK + b"\0"):
            try:
                found = json.loads(body[len(MARK) + 1 :])
            except ValueError:
                return None
            return found if isinstance(found, dict) else None
        at += size + 12
    return None


def hide(picture: bytes, kind: Kind, fields: dict[str, Any], **more: Any) -> bytes:
    """Put the answer into a made-up picture, after its header."""
    text = json.dumps({"kind": kind, "fields": fields, **more}).encode("ascii")
    body = MARK + b"\0" + text
    chunk = b"tEXt" + body
    whole = struct.pack(">I", len(body)) + chunk + struct.pack(">I", zlib.crc32(chunk))
    return picture[:33] + whole + picture[33:]


def dot() -> bytes:
    """The smallest picture, one grey point."""

    def chunk(name: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + name
            + body
            + struct.pack(">I", zlib.crc32(name + body))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\0\x80"))
        + chunk(b"IEND", b"")
    )


def gateway(route: Literal["off", "stand_in"]) -> Reader:
    return StandIn() if route == "stand_in" else Off()
