"""Opaque, bounded, single-process sessions. Restarting invalidates all cookies."""

import secrets
import time
from dataclasses import dataclass, field
from threading import Lock

from app.identity.access import Binding, PolicyUnavailable
from app.identity.oidc import Challenge, Identity, InvalidLogin


@dataclass(frozen=True)
class Session:
    identity: Identity
    binding: Binding | None = None
    csrf: str = field(default_factory=lambda: secrets.token_urlsafe(32))

    @property
    def expires(self) -> float:
        return self.identity.expires


class Sessions:
    def __init__(self) -> None:
        self._entries: dict[str, Challenge | Session] = {}
        self._lock = Lock()

    def current(self, token: str) -> Session:
        with self._lock:
            current = self._entries.get(token)
            if not isinstance(current, Session) or current.expires <= time.time():
                raise InvalidLogin
            return current

    def consume(self, token: str, state: str) -> Challenge:
        with self._lock:
            challenge = self._entries.get(token)
            if (
                not isinstance(challenge, Challenge)
                or challenge.expires <= time.time()
                or state != challenge.state
            ):
                raise InvalidLogin
            del self._entries[token]
            return challenge

    def revoke(self, token: str) -> None:
        with self._lock:
            self._entries.pop(token, None)

    def issue(self, entry: Challenge | Session, replacing: str | None = None) -> str:
        with self._lock:
            now = time.time()
            self._entries = {k: v for k, v in self._entries.items() if v.expires > now}
            if replacing is not None and self._entries.pop(replacing, None) is None:
                raise InvalidLogin
            if entry.expires <= now:
                raise InvalidLogin
            if len(self._entries) >= 2048:
                raise PolicyUnavailable
            token = secrets.token_urlsafe(32)
            self._entries[token] = entry
            return token
