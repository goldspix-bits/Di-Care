from typing import Any
from unittest.mock import patch

import pytest

from app.identity import sync


def test_the_sync_goes_on_after_a_failure() -> None:
    passes: list[int] = []

    def attempt(*_: Any) -> int:
        passes.append(len(passes))
        if len(passes) == 1:
            raise sync.SyncFailed("The relationship service failed")
        return 0

    waited: list[int] = []

    def wait(seconds: int) -> None:
        waited.append(seconds)
        if len(waited) == 3:
            raise KeyboardInterrupt

    nothing: Any = None
    with (
        patch.object(sync, "synchronize", attempt),
        patch("app.identity.sync.time.sleep", wait),
        pytest.raises(KeyboardInterrupt),
    ):
        sync.keep(nothing, nothing, nothing, 60)
    assert (passes, waited) == ([0, 1, 2], [60, 60, 60])
