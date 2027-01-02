import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.identity.oidc import Settings
from tools.demo.__main__ import code, empty, until_reset
from tools.demo.build import TERMS, cameras, scheme
from tools.demo.people import BY_LOGIN, CENTRES, ISSUER, ORIGIN, PEOPLE
from tools.demo.realm import public_realm, realm


def test_the_codes_follow_the_standard() -> None:
    """The last six digits of the examples in RFC 6238."""
    secret = "12345678901234567890"
    for at, expected in ((59, "287082"), (1111111109, "081804"), (20000000000, "353130")):  # fmt: skip
        assert code(secret, at) == expected


def test_the_realm_file_is_the_one_that_is_made_here() -> None:
    text = Path("tools/demo/realm.json").read_text(encoding="utf-8")
    assert text == realm()
    found = json.loads(text)
    assert found["realm"] == ISSUER.rsplit("/", 1)[1]
    assert found["clients"][0]["redirectUris"] == [ORIGIN + "/callback"]
    assert all(u["email"].endswith("@example.invalid") for u in found["users"])


def test_every_centre_says_that_it_is_made_up() -> None:
    assert len(CENTRES) == len({c.id for c in CENTRES}) == 5
    assert all(c.name.endswith("(made up)") for c in CENTRES)
    assert all(re.fullmatch("DEMO-[1-5]", c.code) for c in CENTRES)
    assert len(BY_LOGIN) == len(PEOPLE)
    assert scheme().site_id == cameras()[0].site_id == CENTRES[0].id
    assert {t.payer for t in TERMS} == {"SCHEME-A", "SELF"}


def test_the_demonstration_listens_on_this_computer_only() -> None:
    text = Path("tools/demo/compose.yaml").read_text(encoding="utf-8")
    ports = re.findall(r'^\s+- "([\d.:]+)"$', text, re.MULTILINE)
    assert ports and all(port.startswith("127.0.0.1:") for port in ports)


def test_the_public_realm_holds_no_secret_and_no_administrator() -> None:
    text = Path("tools/demo/public/realm.json").read_text(encoding="utf-8")
    assert text == public_realm()
    assert "demo-login" not in text and "synthetic-otp" not in text
    found = json.loads(text)
    assert found["clients"][0]["redirectUris"] == ["${DI_CARE_DEMO_ORIGIN}/callback"]
    logins = {user["username"] for user in found["users"]}
    assert logins == {p.login for p in PEOPLE if p.role != "admin"}
    for user in found["users"]:
        password, otp = user["credentials"]
        assert password["value"] == "${DEMO_PASSWORD}"
        assert json.loads(otp["secretData"])["value"].startswith("${DEMO_OTP}-")


PUBLIC = dict(
    public_demo=True, assist="stand_in", assignments="database", client_id="x",
    origin="https://demo.example", issuer="https://demo.example/realms/di-care-demo",
)  # fmt: skip


def test_a_public_demonstration_needs_https_and_reads_no_key() -> None:
    assert Settings.model_validate(PUBLIC).made_up
    for wrong in (
        dict(origin="http://demo.example"),
        dict(issuer="http://demo.example/realms/di-care-demo"),
        dict(local_demo=True),
        dict(free_gemini=dict(key_file="/run/key.txt")),
        dict(public_demo=False),
    ):
        with pytest.raises(ValidationError):
            Settings.model_validate(PUBLIC | wrong)


def test_a_local_demonstration_is_never_emptied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://x:x@nowhere/di_care_demo")
    with pytest.raises(SystemExit):
        empty()


def test_the_day_ends_at_five_past_midnight_in_india() -> None:
    assert until_reset(datetime(2027, 1, 2, 18, 34, tzinfo=UTC)) == 60
    assert until_reset(datetime(2027, 1, 2, 18, 35, tzinfo=UTC)) == 24 * 3600
