import os
from pathlib import Path

from fastapi import FastAPI
from sqlalchemy import create_engine

from app.health.routes import router
from app.worker.readiness import router as readiness_router

app = FastAPI(title="Di-Care")
app.include_router(router)
app.include_router(readiness_router)

if config_path := os.getenv("DI_CARE_IDENTITY_CONFIG"):
    from app.identity.oidc import Settings
    from app.identity.routes import create_identity_app
    from app.patients.keys import load_keys

    settings = Settings.model_validate_json(Path(config_path).read_bytes())
    engine = create_engine(
        os.environ["IDENTITY_DATABASE_URL"],
        pool_pre_ping=True,
        connect_args={"connect_timeout": 3, "options": "-c statement_timeout=3000"},
    )
    patients = load_keys(os.getenv("DI_CARE_PATIENT_KEYS"))
    # Marks every page of a report, as the web service marks every screen.
    synthetic = os.getenv("DI_CARE_SYNTHETIC") == "1"
    app.mount(
        "/",
        create_identity_app(settings, engine, patients=patients, synthetic=synthetic),
    )
