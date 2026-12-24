"""The shared error response."""

from collections.abc import Sequence
from pathlib import Path
from traceback import extract_tb
from uuid import uuid4

from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError


def error(
    status: int, code: str, retry: str = "never", fields: Sequence[str] = ()
) -> JSONResponse:
    return JSONResponse(
        dict(code=code, correlation_id=str(uuid4()), retry=retry, fields=list(fields)),
        status_code=status,
    )


def cause(exc: Exception) -> str:
    """The kind of a failure and its place in the code, for the log of the server.

    Messages and values are left out, because they can name a person.
    """
    parts = [type(exc).__name__]
    if isinstance(exc, DBAPIError):
        parts.append(f"SQLSTATE {getattr(exc.orig, 'sqlstate', None)}")
    if isinstance(exc, ValidationError):
        parts += sorted(
            {
                f"{exc.title}.{'.'.join(str(x) for x in e['loc'])} {e['type']}"
                for e in exc.errors(include_input=False, include_context=False)
            }
        )[:5]
    frames = [
        f"{Path(f.filename).name}:{f.lineno}"
        for f in extract_tb(exc.__traceback__)
        if "/app/" in Path(f.filename).as_posix() and "site-packages" not in f.filename
    ]
    return " ".join([*parts, "at", *frames[-3:]])
