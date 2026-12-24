"""The sign-in service of the demonstration: the development realm with more people.

python -m tools.demo.realm writes tools/demo/realm.json again.
"""

import json
from pathlib import Path
from typing import Any

from tools.demo.people import PEOPLE, Person

HERE = Path(__file__).parent
BASE = HERE.parent / "seed/di-care-demo-realm.json"


def _user(person: Person) -> dict[str, Any]:
    return {
        "id": str(person.id),
        "username": person.login,
        "firstName": person.login.capitalize(),
        "lastName": "Demo",
        "email": f"{person.login}@example.invalid",
        "emailVerified": True,
        "enabled": True,
        "credentials": [
            {"type": "password", "value": person.password, "temporary": False},
            {
                "type": "otp",
                "secretData": json.dumps({"value": person.otp}),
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
    found["users"] = [_user(person) for person in PEOPLE]
    return json.dumps(found, indent=2) + "\n"


if __name__ == "__main__":
    (HERE / "realm.json").write_text(realm(), encoding="utf-8", newline="\n")
