import json
import os
from typing import Literal
from urllib.error import URLError
from urllib.request import urlopen

import psycopg
from fastapi import APIRouter, Response
from pydantic import BaseModel

router = APIRouter()
PROBE_TIMEOUT = 2


class ReadinessResponse(BaseModel):
    status: Literal["ready", "unavailable"]
    dependencies: dict[str, bool]


def database_ready(url: str | None) -> bool:
    if not url:
        return False
    try:
        with psycopg.connect(
            url.replace("postgresql+psycopg://", "postgresql://", 1),
            connect_timeout=PROBE_TIMEOUT,
            options="-c statement_timeout=2000",
        ) as connection:
            connection.execute("SELECT 1")
    except psycopg.Error:
        return False
    return True


def http_ready(url: str | None, required_fields: tuple[str, ...] = ()) -> bool:
    if not url:
        return False
    try:
        with urlopen(url, timeout=PROBE_TIMEOUT) as response:
            if not required_fields:
                return bool(response.status == 200)
            document = json.load(response)
            return isinstance(document, dict) and all(
                isinstance(document.get(field), str) and document[field]
                for field in required_fields
            )
    except (URLError, OSError, ValueError):
        return False


@router.get("/ready", include_in_schema=False)
def ready(response: Response) -> ReadinessResponse:
    openfga = os.getenv("OPENFGA_URL")
    dependencies = {
        "database": database_ready(os.getenv("DATABASE_URL")),
        "oidc": http_ready(
            os.getenv("OIDC_DISCOVERY_URL"),
            ("issuer", "authorization_endpoint", "jwks_uri"),
        ),
        "openfga": http_ready(f"{openfga.rstrip('/')}/healthz" if openfga else None),
    }
    if all(dependencies.values()):
        return ReadinessResponse(status="ready", dependencies=dependencies)
    response.status_code = 503
    return ReadinessResponse(status="unavailable", dependencies=dependencies)
