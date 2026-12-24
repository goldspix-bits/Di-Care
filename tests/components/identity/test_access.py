from fastapi.testclient import TestClient

from app.main import app


def test_identity_requires_explicit_configuration() -> None:
    with TestClient(app) as client:
        assert client.get("/api/v1/me/contexts").status_code == 404


def test_default_deny_with_minimal_reader() -> None:
    from app.identity.access import FixedRoles

    matrix = FixedRoles()
    assert matrix.permits("capture", "site.read")
    assert matrix.permits("capture", "context.select")
    assert not matrix.permits("capture", "clearance")
    assert not matrix.permits("capture", "approval")
    assert not matrix.permits("superuser", "site.read")
    assert not matrix.permits("unknown", "context.select")
    # Stores staff see no patient. Technicians keep no stock and end no clinical work.
    for action in ("session.read", "roster.read", "followup.read", "loop.read"):
        assert not matrix.permits("stores", action)
        assert matrix.permits("technician", action)
    for action in ("followup.resolve", "handover.close_clinical", "stock.count"):
        assert not matrix.permits("technician", action)
        assert matrix.permits("capture", action)
    assert matrix.permits("stores", "stock.count")
    # Whoever gives access gets none to care, stock, money or the audit by it.
    for action in (
        "session.read",
        "session.start",
        "stock.read",
        "finance.review.read",
        "audit.search",
        "digest.read",
    ):
        assert not matrix.permits("admin", action)
    assert not matrix.permits("capture", "session.release")
