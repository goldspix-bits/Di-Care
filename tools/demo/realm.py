"""The sign-in service of the demonstration: the development realm with more people.

python -m tools.demo.realm writes tools/demo/realm.json and public/realm.json again.
"""

import json
from pathlib import Path
from typing import Any

from tools.demo.people import PEOPLE, Person

HERE = Path(__file__).parent
BASE = HERE.parent / "seed/di-care-demo-realm.json"


# The sign-in service fills these in when it starts, from its own settings.
PASSWORD = "${DEMO_PASSWORD}"
OTP = "${DEMO_OTP}"


def _user(person: Person, password: str, otp: str) -> dict[str, Any]:
    return {
        "id": str(person.id),
        "username": person.login,
        "firstName": person.login.capitalize(),
        "lastName": "Demo",
        "email": f"{person.login}@example.invalid",
        "emailVerified": True,
        "enabled": True,
        "credentials": [
            {"type": "password", "value": password, "temporary": False},
            {
                "type": "otp",
                "secretData": json.dumps({"value": otp}),
                "credentialData": json.dumps(
                    {
                        "subType": "totp",
                        "digits": 6,
                        "period": 30,
                        "algorithm": "HmacSHA1",
                        "counter": 0,
                    }
                ),
            },
        ],
    }


def realm() -> str:
    found: Any = json.loads(BASE.read_text(encoding="utf-8"))
    found["users"] = [_user(p, p.password, p.otp) for p in PEOPLE]
    return json.dumps(found, indent=2) + "\n"


def public_realm() -> str:
    """No secret is in this file, and nobody who gives access can sign in."""
    found: Any = json.loads(BASE.read_text(encoding="utf-8"))
    found["clients"][0]["redirectUris"] = ["${DI_CARE_DEMO_ORIGIN}/callback"]
    found["users"] = [
        _user(p, PASSWORD, f"{OTP}-{p.login}") for p in PEOPLE if p.role != "admin"
    ]
    return json.dumps(found, indent=2) + "\n"


if __name__ == "__main__":
    for name, text in (("realm.json", realm()), ("public/realm.json", public_realm())):
        (HERE / name).write_text(text, encoding="utf-8", newline="\n")
