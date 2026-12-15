from fastapi import FastAPI

from app.health.routes import router

app = FastAPI(title="Di-Care")
app.include_router(router)
