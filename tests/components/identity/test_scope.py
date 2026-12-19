from uuid import uuid4

import pytest
from sqlalchemy import create_engine

from app.identity.scope import Scope


def test_missing_grant_cannot_open_a_transaction() -> None:
    with pytest.raises(ValueError):
        Scope(uuid4(), uuid4(), uuid4(), uuid4(), None)  # type: ignore[arg-type]


def test_unsupported_database_cannot_silently_disable_row_security() -> None:
    from app.identity.scope import scoped_transaction

    scope = Scope(uuid4(), uuid4(), uuid4(), uuid4(), uuid4())
    with pytest.raises(PermissionError):
        with scoped_transaction(create_engine("sqlite://"), scope):
            pytest.fail("entered a transaction without row security")
