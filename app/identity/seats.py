"""Short codes that open a session again on one shared tablet.

A code works only on the tablet where its owner set it, for one shift after a full login,
and never as a second factor. Everything is in memory: a restart forgets all codes.
"""

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass, field, replace
from threading import Lock
from uuid import UUID

from app.identity.access import PolicyUnavailable, Selection
from app.identity.oidc import Identity, InvalidLogin
from app.identity.scope import Scope

SHIFT = 12 * 3600
TRIES = 5
MEMBERS = 30
SEATS = 512


def too_simple(code: str) -> bool:
    """A repeated digit, or digits that count up or down."""
    steps = {int(b) - int(a) for a, b in zip(code, code[1:], strict=False)}
    return len(steps) == 1 and steps <= {-1, 0, 1}


def _hash(code: str, salt: bytes) -> bytes:
    return hashlib.scrypt(code.encode(), salt=salt, n=2**14, r=8, p=1)


@dataclass(frozen=True)
class Member:
    """`identity.signed_in` is the full login that this code continues."""

    name: str
    identity: Identity
    selection: Selection
    scope: Scope
    salt: bytes
    digest: bytes
    wrong: int = 0

    @property
    def until(self) -> float:
        return self.identity.signed_in + SHIFT


@dataclass
class Seat:
    device_id: UUID
    expires: float
    members: dict[str, Member] = field(default_factory=dict)


class Seats:
    def __init__(self) -> None:
        self._seats: dict[str, Seat] = {}
        self._lock = Lock()

    def _find(self, token: str) -> Seat | None:
        now = time.time()
        seat = self._seats.get(token)
        if seat is None or seat.expires <= now:
            return None
        seat.members = {k: m for k, m in seat.members.items() if m.until > now}
        return seat

    def add(
        self, token: str, device_id: UUID, identity: Identity, selection: Selection,
        scope: Scope, name: str, code: str,
    ) -> str:  # fmt: skip
        """Return the token of the seat. A person has one code on each tablet."""
        salt = secrets.token_bytes(16)
        member = Member(name, identity, selection, scope, salt, _hash(code, salt))
        now = time.time()
        if member.until <= now:
            raise InvalidLogin
        with self._lock:
            self._seats = {k: s for k, s in self._seats.items() if s.expires > now}
            seat = self._find(token)
            if seat is None or seat.device_id != device_id:
                if len(self._seats) >= SEATS:
                    raise PolicyUnavailable
                token, seat = secrets.token_urlsafe(32), Seat(device_id, 0)
                self._seats[token] = seat
            self._drop(seat, identity.subject)
            if len(seat.members) >= MEMBERS:
                raise PolicyUnavailable
            seat.members[secrets.token_urlsafe(12)] = member
            seat.expires = max(m.until for m in seat.members.values())
            return token

    def people(self, token: str) -> dict[str, str]:
        with self._lock:
            seat = self._find(token)
            return {k: m.name for k, m in seat.members.items()} if seat else {}

    def name_of(self, token: str, subject: str) -> str | None:
        with self._lock:
            seat = self._find(token)
            members = seat.members.values() if seat else ()
            return next(
                (m.name for m in members if m.identity.subject == subject), None
            )

    def open(self, token: str, person: str, code: str) -> tuple[Member, UUID]:
        """Check a code. The fifth wrong one in a row removes it."""
        with self._lock:
            seat = self._find(token)
            member = seat.members.get(person) if seat else None
            if seat is None or member is None or member.wrong >= TRIES:
                raise InvalidLogin
            # Count first, so that tries at the same time cannot share one.
            seat.members[person] = replace(member, wrong=member.wrong + 1)
        right = hmac.compare_digest(_hash(code, member.salt), member.digest)
        with self._lock:
            counted = seat.members.get(person)
            if right and counted is not None:
                seat.members[person] = replace(counted, wrong=0)
            elif counted is not None and counted.wrong >= TRIES:
                del seat.members[person]
        if not right:
            raise InvalidLogin
        return member, seat.device_id

    @staticmethod
    def _drop(seat: Seat, subject: str) -> None:
        seat.members = {
            k: m for k, m in seat.members.items() if m.identity.subject != subject
        }

    def forget(self, token: str, subject: str) -> None:
        with self._lock:
            if seat := self._find(token):
                self._drop(seat, subject)

    def close(self, token: str) -> None:
        with self._lock:
            self._seats.pop(token, None)
