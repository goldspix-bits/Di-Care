"""Receive the reports of installations: one address, and nothing to read there."""

import os

from fastapi import FastAPI, Request, Response
from pydantic import ValidationError
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from app.usage.contracts import UsageReport

LARGEST = 1000


def create_app(engine: Engine) -> FastAPI:
    app = FastAPI(title="Di-Care reports", openapi_url=None)

    @app.post("/v1/reports", status_code=204)
    async def receive(request: Request) -> Response:
        body = b""
        async for part in request.stream():
            body += part
            if len(body) > LARGEST:
                return Response(status_code=413)
        try:
            report = UsageReport.model_validate_json(body)
        except ValidationError:
            return Response(status_code=422)
        return Response(status_code=await _keep(engine, report))

    return app


async def _keep(engine: Engine, report: UsageReport) -> int:
    from fastapi.concurrency import run_in_threadpool

    def write() -> int:
        try:
            with engine.begin() as conn:
                conn.execute(
                    text("""SELECT public.collect(:deployment_id, :deployment_type,
                                :release, :event, :week_start, :scan_used)"""),
                    report.model_dump(exclude={"schema_version"}),
                )
        except DBAPIError as error:
            state = getattr(error.orig, "sqlstate", None) or ""
            # What the rules refuse will never fit. Anything else may work later.
            return 422 if state[:2] in ("22", "23") else 503
        except SQLAlchemyError:
            return 503
        return 204

    return await run_in_threadpool(write)


def create() -> FastAPI:
    return create_app(
        create_engine(
            os.environ["COLLECTOR_DATABASE_URL"],
            pool_pre_ping=True,
            connect_args={"connect_timeout": 3, "options": "-c statement_timeout=3000"},
        )
    )
