from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

from app.identity.access import Access
from app.jobs.weekly import make_due


def test_one_place_does_not_stop_the_others() -> None:
    places = [
        SimpleNamespace(
            account=f"boss-{n}", operator_id=UUID(int=1), site_id=UUID(int=n),
            entity_id=None,
        )
        for n in (1, 2, 3)
    ]  # fmt: skip

    def held(account: str) -> tuple[Any, ...]:
        own = int(account[-1])
        # This person manages another place as well. That one has its own turn.
        return tuple(
            SimpleNamespace(scope=SimpleNamespace(
                operator_id=UUID(int=1), site_id=UUID(int=n), entity_id=None))
            for n in (own, 9)
        )  # fmt: skip

    engine = MagicMock()
    rows = engine.connect.return_value.__enter__.return_value.execute.return_value
    rows.all.return_value = places
    access = cast(Access, SimpleNamespace(engine=engine, issuer="i", held=held))
    seen = []

    def monday(_: Access, account: str, binding: Any) -> UUID | None:
        seen.append((account, binding.scope.site_id.int))
        if account == "boss-1":
            raise PermissionError
        return uuid4() if account == "boss-2" else None

    with patch("app.jobs.weekly.run_monday", monday):
        assert make_due(access) == (1, 1)
    assert seen == [("boss-1", 1), ("boss-2", 2), ("boss-3", 3)]
