from fastapi import FastAPI

from app.health.routes import router
from app.worker.readiness import router as readiness_router

app = FastAPI(title="Di-Care")
app.include_router(router)
app.include_router(readiness_router)
