"""The log names a failure without showing what it was about."""

from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import OperationalError

from app.identity.errors import cause, error


class Row(BaseModel):
    amount: int


def test_a_database_failure_shows_its_code_and_no_statement() -> None:
    class Cancelled(Exception):
        sqlstate = "57014"

    failure = OperationalError("SELECT secret", {"name": "Patient"}, Cancelled("Pat"))
    assert cause(failure) == "OperationalError SQLSTATE 57014 at"
    assert isinstance(error(503, "identity_unavailable", "later"), JSONResponse)


def test_a_wrong_row_shows_the_field_and_no_value() -> None:
    try:
        Row.model_validate({"amount": "Patient"})
    except ValueError as exc:
        found = cause(exc)
    assert found.startswith("ValidationError Row.amount int_parsing at")
    assert "Patient" not in found
