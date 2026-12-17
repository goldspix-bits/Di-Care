from fastapi import FastAPI

from app.health.routes import router as health_router
from app.worker.readiness import router as readiness_router

# Job execution is added by the streams that own the queues.
app = FastAPI(title="Di-Care worker", docs_url=None, openapi_url=None)
app.include_router(health_router)
app.include_router(readiness_router)
