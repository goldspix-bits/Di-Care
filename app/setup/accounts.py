"""Accounts in the bundled sign-in service, each with a second factor from the start.

Somebody who could add a second factor with a password alone would gain nothing by it.
So the person who makes the account hands over both, face to face.
"""

import json
import re
import secrets
from base64 import b32encode
from dataclasses import dataclass
from urllib.parse import quote
from uuid import UUID

import httpx

LOGIN = re.compile(r"[a-z0-9][a-z0-9._-]{1,62}")


class NotPossible(RuntimeError):
    pass


@dataclass(frozen=True)
class NewAccount:
    id: UUID
    login: str
    password: str
    # For an authenticator app, as a link or typed in.
    secret: str

    @property
    def link(self) -> str:
        label = quote(f"Di-Care:{self.login}")
        return f"otpauth://totp/{label}?secret={self.secret}&issuer=Di-Care"


@dataclass(frozen=True)
class SignIn:
    """The administration of the sign-in service, reached inside the installation."""

    client: httpx.Client
    realm: str
    admin: str
    password: str

    def _headers(self) -> dict[str, str]:
        answer = self.client.post(
            "/realms/master/protocol/openid-connect/token",
            data=dict(
                grant_type="password", client_id="admin-cli", username=self.admin,
                password=self.password,
            ),
        )  # fmt: skip
        if answer.status_code in (400, 401):
            raise NotPossible("The sign-in service refused its administrator")
        token = answer.raise_for_status().json()["access_token"]
        return {"authorization": f"Bearer {token}"}

    def find(self, login: str) -> tuple[UUID, str]:
        found = (
            self.client.get(
                f"/admin/realms/{self.realm}/users",
                params={"username": login, "exact": "true"},
                headers=self._headers(),
            )
            .raise_for_status()
            .json()
        )
        if len(found) != 1:
            raise NotPossible(f"There is no account {login}. Make it first")
        name = f"{found[0].get('firstName', '')} {found[0].get('lastName', '')}"
        return UUID(found[0]["id"]), name.strip()

    def add(self, login: str, first_name: str, last_name: str) -> NewAccount:
        if not LOGIN.fullmatch(login):
            raise NotPossible("Use small letters, digits, dots, - and _ for a login")
        # The service uses the characters of this text as the key. An app wants Base32.
        key = secrets.token_hex(10)
        password = secrets.token_urlsafe(12)
        answer = self.client.post(
            f"/admin/realms/{self.realm}/users",
            headers=self._headers(),
            json=dict(
                username=login, firstName=first_name, lastName=last_name,
                email=f"{login}@accounts.invalid", emailVerified=True, enabled=True,
                credentials=[
                    dict(type="password", value=password, temporary=True),
                    dict(
                        type="otp",
                        secretData=json.dumps({"value": key}),
                        credentialData=json.dumps(
                            dict(subType="totp", digits=6, period=30, counter=0,
                                 algorithm="HmacSHA1")
                        ),
                    ),
                ],
            ),
        )  # fmt: skip
        if answer.status_code == 409:
            raise NotPossible(f"There is an account {login} already")
        answer.raise_for_status()
        number, _ = self.find(login)
        return NewAccount(number, login, password, b32encode(key.encode()).decode())
