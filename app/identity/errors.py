"""The shared error response."""

from collections.abc import Sequence
from uuid import uuid4

from fastapi.responses import JSONResponse


def error(
    status: int, code: str, retry: str = "never", fields: Sequence[str] = ()
) -> JSONResponse:
    return JSONResponse(
        dict(code=code, correlation_id=str(uuid4()), retry=retry, fields=list(fields)),
        status_code=status,
    )
