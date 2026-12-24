"""What a stranger gets has to fit together."""

import json
import re
from decimal import Decimal
from pathlib import Path

import pytest

from app.identity.oidc import Settings
from app.setup.__main__ import LOGINS, PASSWORD, read_centre
from app.setup.accounts import NewAccount
from app.setup.centre import Centre, NotPossible
from tools.recovery.__main__ import LOGINS as RESTORED
from tools.release.notices import TARGET, notices

INSTALL = Path("deploy/install")


def test_the_list_of_other_parts_is_the_present_one() -> None:
    assert TARGET.read_text(encoding="utf-8") == notices()


def test_the_samples_are_accepted_as_they_are() -> None:
    settings = Settings.model_validate_json(
        (INSTALL / "care.example.json").read_bytes()
    )
    assert not settings.local_demo and settings.step_up
    centre = read_centre(INSTALL / "centre.example.json")
    assert centre.loops[0].limits[0].maximum == Decimal(50)


def test_the_sign_in_is_the_tested_one_without_its_people() -> None:
    demo = json.loads(
        Path("tools/seed/di-care-demo-realm.json").read_text(encoding="utf-8")
    )
    realm = json.loads((INSTALL / "realm.json").read_text(encoding="utf-8"))
    assert "users" not in realm
    for same in ("authenticationFlows", "authenticatorConfig", "browserFlow"):
        assert realm[same] == demo[same]
    # Nobody can add a second factor alone, with only a password.
    actions = {one["alias"]: one["enabled"] for one in realm["requiredActions"]}
    assert actions == {"CONFIGURE_TOTP": False, "UPDATE_PASSWORD": True}
    assert realm["clients"][0]["redirectUris"] == ["${CARE_ORIGIN}/callback"]


def test_only_the_proxy_can_be_reached_and_no_secret_is_in_the_files() -> None:
    text = (INSTALL / "compose.yaml").read_text(encoding="utf-8")
    assert text.count("ports:") == 1
    assert '":443' not in text and "internal: true" in text
    images = re.findall(r"image: (\S+)", text)
    assert all("@sha256:" in one or one.startswith("di-care") for one in images)
    for line in re.findall(r"^.*(?:PASSWORD|_URL): .*$", text, re.MULTILINE):
        assert "${" in line or "://oidc" in line or "://postgres" in line, line
    # A backup is restored with the passwords of the same three logins.
    assert set(RESTORED) == {*LOGINS, "keycloak"}
    assert all(f"${{{name}:?}}" in text for name in RESTORED.values())


def test_every_mistake_in_a_centre_is_named(tmp_path: Path) -> None:
    file = tmp_path / "centre.json"
    sample = json.loads((INSTALL / "centre.example.json").read_text(encoding="utf-8"))
    sample["loops"][0]["stations"] = ["Bay 1", "Bay 1"]
    file.write_text(json.dumps(sample), encoding="utf-8")
    with pytest.raises(NotPossible, match="its own name"):
        read_centre(file)
    sample["loops"][0]["stations"] = ["Bay 1"]
    del sample["loops"][0]["limits"]
    file.write_text(json.dumps(sample), encoding="utf-8")
    with pytest.raises(NotPossible, match="loops.0.limits: Field required"):
        read_centre(file)
    with pytest.raises(NotPossible, match="cannot be read"):
        read_centre(tmp_path / "missing.json")
    assert Centre.model_validate({**sample, "loops": []}).loops == ()


def test_an_authenticator_app_can_read_the_link() -> None:
    from uuid import UUID

    account = NewAccount(UUID(int=1), "nurse.one", "secret", "ABCDEFGH")
    assert account.link == (
        "otpauth://totp/Di-Care%3Anurse.one?secret=ABCDEFGH&issuer=Di-Care"
    )
    # Nothing in a password can end the SQL text that holds it.
    assert PASSWORD.fullmatch("0" * 64) and not PASSWORD.fullmatch("0" * 32 + "'")
