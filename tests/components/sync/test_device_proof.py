"""A tablet from before the proof rule must not keep a secret that can be guessed."""

from contextlib import contextmanager
from typing import Iterator
from uuid import UUID

import pytest

from app.identity.access import Binding
from app.identity.scope import Scope
from app.sessions.lifecycle import Refused
from app.sync.service import read_copy

DEVICE = UUID(int=60)
BINDING = Binding(
    subject="synthetic",
    role="capture",
    scope=Scope(*(UUID(int=value) for value in range(1, 6))),
)


class _Access:
    engine = object()

    def read(self, subject: str, binding: Binding, action: str) -> str:
        return action


class _Found:
    revoked_at = None


class _Answer:
    def one_or_none(self) -> _Found:
        return _Found()


class _Conn:
    def __init__(self) -> None:
        self.offered: list[str] = []

    def execute(self, *_args: object, **_kwargs: object) -> _Answer:
        return _Answer()

    def scalar(self, _statement: object, params: dict[str, str] | None = None) -> bool:
        # The real function keeps the first secret of an older tablet.
        if params is not None and "proof" in params:
            self.offered.append(params["proof"])
        return False


def test_an_old_tablet_is_not_registered_with_a_short_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = _Conn()

    @contextmanager
    def opened(*_args: object, **_kwargs: object) -> Iterator[_Conn]:
        yield conn

    monkeypatch.setattr("app.sync.service.scoped_transaction", opened)

    def ask(proof: str) -> None:
        read_copy(_Access(), "synthetic", BINDING, DEVICE, proof)  # type: ignore[arg-type]

    for proof in ("x", "3" * 31, "3" * 129):
        with pytest.raises(Refused) as caught:
            ask(proof)
        assert caught.value.code == "device_not_proven"
    for proof in ("3" * 32, "3" * 128):
        with pytest.raises(Refused) as caught:
            ask(proof)
        assert caught.value.code == "device_not_proven"
    assert conn.offered == ["3" * 32, "3" * 128]
