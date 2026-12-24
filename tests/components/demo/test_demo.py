import json
import re
from pathlib import Path

from tools.demo.__main__ import code
from tools.demo.build import TERMS, cameras, scheme
from tools.demo.people import BY_LOGIN, CENTRES, ISSUER, ORIGIN, PEOPLE
from tools.demo.realm import realm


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
