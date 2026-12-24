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


@dataclass(frozen=True)
class Pending:
    """The challenge was consumed, but its issuer exchange may still be cancelled."""

    expires: float


@dataclass(frozen=True)
class StepUpRequest:
    """A second-factor login for one action, started inside a live session."""

    challenge: Challenge
    session: Session
    action: str
    object_ref: str


@dataclass
class Lineage:
    token: str
    entry: Challenge | Pending | Session
    step_up: StepUpRequest | None = None


class Sessions:
    def __init__(self) -> None:
        # Older tokens can only revoke a successor, never authenticate or rotate.
        self._entries: dict[str, Lineage] = {}
        self._lock = Lock()

    def _active(self, token: str) -> Lineage:
        line = self._entries.get(token)
        if line is None or line.token != token or line.entry.expires <= time.time():
            raise InvalidLogin
        return line

    def current(self, token: str) -> Session:
        with self._lock:
            current = self._active(token).entry
            if not isinstance(current, Session):
                raise InvalidLogin
            return current

    def step_up(self, token: str, request: StepUpRequest) -> None:
        with self._lock:
            line = self._active(token)
            if line.entry is not request.session:
                raise InvalidLogin
            line.step_up = request

    def consume(self, token: str, state: str) -> Challenge | StepUpRequest:
        with self._lock:
            line = self._active(token)
            request = line.step_up
            if isinstance(line.entry, Session) and request is not None:
                challenge = request.challenge
                if state != challenge.state or challenge.expires <= time.time():
                    raise InvalidLogin
                line.step_up = None
                return request
            challenge = line.entry  # type: ignore[assignment]
            if not isinstance(challenge, Challenge) or state != challenge.state:
                raise InvalidLogin
            line.entry = Pending(challenge.expires)
            return challenge

    def revoke(self, token: str) -> None:
        with self._lock:
            line = self._entries.get(token)
            self._entries = {k: v for k, v in self._entries.items() if v is not line}

    def unlock(self, entry: Session, replacing: str) -> str:
        """Open a session with a short code. Whoever worked here before is locked out."""
        self.revoke(replacing)
        with self._lock:
            now = time.time()
            self._entries = {
                k: v for k, v in self._entries.items() if v.entry.expires > now
            }
            if entry.expires <= now:
                raise InvalidLogin
            if len(self._entries) >= 2048:
                raise PolicyUnavailable
            token = secrets.token_urlsafe(32)
            self._entries[token] = Lineage(token, entry)
            return token

    def issue(self, entry: Challenge | Session, replacing: str | None = None) -> str:
        with self._lock:
            now = time.time()
            self._entries = {
                k: v for k, v in self._entries.items() if v.entry.expires > now
            }
            if isinstance(entry, Challenge):
                # Switch immediately, before discovery. A request carrying an
                # earlier cookie may race a context rotation or token exchange.
                line = self._entries.get(replacing or "")
            else:
                line = self._active(replacing or "")
                if isinstance(line.entry, Challenge):
                    raise InvalidLogin
                if (
                    isinstance(line.entry, Session)
                    and entry.identity != line.entry.identity
                ):
                    raise InvalidLogin
            if entry.expires <= now:
                raise InvalidLogin
            if len(self._entries) >= 2048:
                if line is not None:
                    self._entries = {
                        k: v for k, v in self._entries.items() if v is not line
                    }
                raise PolicyUnavailable
            token = secrets.token_urlsafe(32)
            if line is None:
                line = Lineage(token, entry)
            else:
                line.token = token
                line.entry = entry
                line.step_up = None
            self._entries[token] = line
            return token
