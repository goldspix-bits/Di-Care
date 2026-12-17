from fastapi.testclient import TestClient
from pytest import MonkeyPatch

from app.main import app


def test_readiness_without_config_fails_closed(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("OIDC_DISCOVERY_URL", raising=False)
    monkeypatch.delenv("OPENFGA_URL", raising=False)

    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        result = client.get("/ready")
        assert result.status_code == 503
        assert result.json() == {
            "status": "unavailable",
            "dependencies": {
                "database": False,
                "oidc": False,
                "openfga": False,
            },
        }
