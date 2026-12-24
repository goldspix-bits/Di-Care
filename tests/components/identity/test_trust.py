import ssl
from pathlib import Path

import pytest

from app.identity.trust import trusted


def test_certificates_are_always_checked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("DI_CARE_CA_FILE", raising=False)
    usual = trusted()
    assert usual.verify_mode is ssl.CERT_REQUIRED and usual.check_hostname
    # A setting that leads nowhere is a fault, and no reason to trust less or more.
    monkeypatch.setenv("DI_CARE_CA_FILE", str(tmp_path / "missing.crt"))
    with pytest.raises(OSError):
        trusted()
    broken = tmp_path / "broken.crt"
    broken.write_text("nothing", encoding="ascii")
    monkeypatch.setenv("DI_CARE_CA_FILE", str(broken))
    with pytest.raises(ssl.SSLError):
        trusted()
