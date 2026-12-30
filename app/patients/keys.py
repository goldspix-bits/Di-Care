"""Seal patient references with keys of their operator, kept outside the database."""

import hashlib
import hmac
import secrets
from base64 import b64decode, b64encode
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid5

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

SEALED = "enc:v1:"


class PatientKeyError(ValueError):
    """A key is missing or wrong. Nothing is shown or saved, and the answer is a 503."""


def _is_key(value: str) -> str:
    if len(b64decode(value, validate=True)) != 32:
        raise ValueError("A key has 32 bytes in base64")
    return value


Key = Annotated[str, AfterValidator(_is_key)]
KeyName = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,31}$")]


class OperatorKeys(BaseModel):
    """`current` seals. The other keys only open what they sealed before."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    current: KeyName
    keys: dict[KeyName, Key] = Field(repr=False)
    # Makes the numbers of patients impossible to guess. It can never change.
    lookup: Key | None = Field(default=None, repr=False)

    @model_validator(mode="after")
    def check(self) -> "OperatorKeys":
        values = [*self.keys.values(), *([self.lookup] if self.lookup else [])]
        if self.current not in self.keys or len(set(values)) != len(values):
            raise ValueError("Name a current key, and use each key once")
        return self


class PatientKeys(BaseModel):
    """An operator without keys can store nothing. What it stored before stays readable."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    operators: dict[UUID, OperatorKeys] = {}
    # Only for the isolated local demonstration, where an operator may have no keys.
    synthetic: bool = False

    @model_validator(mode="after")
    def check(self) -> "PatientKeys":
        used = [
            key
            for own in self.operators.values()
            for key in (*own.keys.values(), own.lookup)
            if key
        ]
        if len(set(used)) != len(used):
            raise ValueError("Operators never share a key")
        return self

    def _own(self, operator: UUID) -> OperatorKeys | None:
        own = self.operators.get(operator)
        if own is None and not self.synthetic:
            raise PatientKeyError("This operator has no key, so nothing is stored")
        return own

    def seal(self, operator: UUID, batch: UUID, line: int, reference: str) -> str:
        own = self._own(operator)
        if own is None:
            return reference
        nonce = secrets.token_bytes(12)
        sealed = AESGCM(b64decode(own.keys[own.current])).encrypt(
            nonce, reference.encode(), _place(operator, batch, line)
        )
        return f"{SEALED}{own.current}:{b64encode(nonce + sealed).decode()}"

    def open(self, operator: UUID, batch: UUID, line: int, stored: str) -> str:
        """Open a reference in the row where it was sealed. A moved one stays shut."""
        if not stored.startswith(SEALED):
            return stored
        name, _, body = stored.removeprefix(SEALED).partition(":")
        own = self.operators.get(operator)
        if own is None or name not in own.keys:
            raise PatientKeyError("No key for this patient reference")
        try:
            raw = b64decode(body, validate=True)
            opened = AESGCM(b64decode(own.keys[name])).decrypt(
                raw[:12], raw[12:], _place(operator, batch, line)
            )
        except (InvalidTag, ValueError):
            raise PatientKeyError("This patient reference does not open") from None
        return opened.decode()

    def seal_file(self, operator: UUID, file: UUID, content: bytes) -> bytes:
        own = self._own(operator)
        if own is None:
            return content
        nonce = secrets.token_bytes(12)
        sealed = AESGCM(b64decode(own.keys[own.current])).encrypt(
            nonce, content, f"{operator}:file:{file}".encode()
        )
        return f"{SEALED}{own.current}:".encode() + nonce + sealed

    def open_file(self, operator: UUID, file: UUID, stored: bytes) -> bytes:
        if not stored.startswith(SEALED.encode()):
            return stored
        name, _, raw = stored.removeprefix(SEALED.encode()).partition(b":")
        own = self.operators.get(operator)
        key = own and own.keys.get(name.decode(errors="replace"))
        if not key:
            raise PatientKeyError("No key for this file")
        try:
            return AESGCM(b64decode(key)).decrypt(
                raw[:12], raw[12:], f"{operator}:file:{file}".encode()
            )
        except (InvalidTag, ValueError):
            raise PatientKeyError("This file does not open") from None

    def is_current(self, operator: UUID, stored: str) -> bool:
        own = self.operators.get(operator)
        return own is None or stored.startswith(f"{SEALED}{own.current}:")

    def patient_id(self, operator: UUID, reference: str) -> UUID:
        """One opaque identity per operator for a register's patient reference."""
        lookup = self._lookup(operator)
        if lookup is None:
            return uuid5(operator, "patient:" + reference)
        digest = hmac.digest(lookup, b"patient:" + reference.encode(), hashlib.sha256)
        # Marked like the unkeyed numbers, which are also made from a hash.
        return UUID(bytes=digest[:16], version=5)

    def mark(self, operator: UUID, fingerprint: str) -> str:
        """Keep the plain fingerprint of a booking out, because it can be guessed."""
        lookup = self._lookup(operator)
        if lookup is None:
            return fingerprint
        return hmac.new(
            lookup, b"booking:" + fingerprint.encode(), hashlib.sha256
        ).hexdigest()

    def _lookup(self, operator: UUID) -> bytes | None:
        own = self._own(operator)
        return b64decode(own.lookup) if own and own.lookup else None


def _place(operator: UUID, batch: UUID, line: int) -> bytes:
    return f"{operator}:{batch}:{line}".encode()


def load_keys(path: str | None) -> PatientKeys:
    if not path:
        return PatientKeys()
    ring = PatientKeys.model_validate_json(Path(path).read_bytes())
    if ring.synthetic:
        raise ValueError("A key file cannot switch the protection off")
    return ring
