"""Authorization code login for a single configured issuer and public client."""

import base64
import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.assist.camera.policy import Camera
from app.assist.gemini import FreeGemini
from app.finance.comparison.terms import BillingTerm
from app.finance.expenses.policy import ExpensePolicy
from app.finance.scheme.policy import SchemeIntake
from app.identity.access import Binding, PolicyUnavailable
from app.identity.relationships import Relationships
from app.identity.trust import trusted
from app.stock.counts.rules import CentreVariance


class InvalidLogin(Exception):
    pass


class StepUp(BaseModel):
    """The provider's name for a login with a second factor."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    acr: str = Field(min_length=1)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    issuer: str
    client_id: str = Field(min_length=1)
    origin: str
    # With "database", administrators manage access on the screen.
    assignments: Literal["file", "database"] = "file"
    bindings: tuple[Binding, ...] = ()
    local_demo: bool = False
    # Made-up centres behind a public address, with the protections of a real one.
    public_demo: bool = False
    variance: tuple[CentreVariance, ...] = ()
    billing: tuple[BillingTerm, ...] = ()
    expenses: ExpensePolicy | None = None
    scheme: SchemeIntake | None = None
    # Reads photos. The stand-in only knows made-up pictures.
    assist: Literal["off", "stand_in"] = "off"
    # Reads made-up pictures in the place of the stand-in, and drafts the weekly text.
    free_gemini: FreeGemini | None = None
    # With "prepared", the head office reads figures that `app.jobs.network` keeps ready.
    head_office: Literal["live", "prepared"] = "live"
    cameras: tuple[Camera, ...] = ()
    relationships: Relationships | None = None
    step_up: StepUp | None = None

    @model_validator(mode="after")
    def check_deployment(self) -> "Settings":
        centres = [(v.operator_id, v.site_id, v.entity_id) for v in self.variance]
        if len(set(centres)) != len(centres):
            raise ValueError("A centre has two entries in `variance`")
        origin, issuer = urlsplit(self.origin), urlsplit(self.issuer)
        if self.free_gemini and not (self.local_demo and self.assist == "stand_in"):
            raise ValueError("The free tier is only for the local demonstration")
        if self.local_demo and self.public_demo:
            raise ValueError("A demonstration is either local or public")
        if self.local_demo:
            if self.origin != "http://127.0.0.1:8765" or self.issuer not in (
                "http://oidc:8080/realms/di-care-demo",
                "http://127.0.0.1:8080/realms/di-care-demo",
            ):
                raise ValueError(
                    "Demo configuration is restricted to the local test stack"
                )
        elif self.assist == "stand_in" and not self.public_demo:
            raise ValueError("The stand-in is only for the local test stack")
        elif origin.scheme != "https" or issuer.scheme != "https":
            raise ValueError("HTTPS required")
        elif self.relationships and not self.relationships.encrypted:
            raise ValueError("HTTPS required for the relationship service")
        for url in (issuer, origin):
            if (
                not url.hostname
                or url.username is not None
                or url.query
                or url.fragment
            ):
                raise ValueError("Invalid service URL")
        if origin.path or self.issuer.endswith("/"):
            raise ValueError("Use a bare origin and an issuer without trailing slash")
        if (self.assignments == "file") != ("bindings" in self.model_fields_set):
            raise ValueError("Bindings belong in the file or in the database")
        mapped = {(t.booked_service, t.payer, t.ownership) for t in self.billing}
        if len(mapped) != len(self.billing):
            raise ValueError("Each billing term must be unique")
        unique = {(b.subject, b.selection) for b in self.bindings}
        if len(unique) != len(self.bindings):
            raise ValueError("Ambiguous context")
        return self

    @property
    def made_up(self) -> bool:
        """Only a demonstration. Nothing in it is about a real person."""
        return self.local_demo or self.public_demo

    @property
    def callback(self) -> str:
        return self.origin + "/callback"


@dataclass(frozen=True)
class Challenge:
    state: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    verifier: str = field(default_factory=lambda: secrets.token_urlsafe(48))
    nonce: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    expires: float = field(default_factory=lambda: time.time() + 180)

    @property
    def started(self) -> float:
        return self.expires - 180


@dataclass(frozen=True)
class Identity:
    subject: str
    expires: float
    acr: str | None = None
    authenticated_at: int | None = None
    # When the person last signed in at the provider. A short code does not move it.
    signed_in: float = field(default_factory=time.time)


@dataclass(frozen=True)
class Provider:
    settings: Settings

    def metadata(self, client: httpx.Client) -> dict[str, str]:
        issuer = self.settings.issuer
        document = (
            client.get(issuer + "/.well-known/openid-configuration")
            .raise_for_status()
            .json()
        )
        if not isinstance(document, dict) or document.get("issuer") != issuer:
            raise PolicyUnavailable
        endpoints = {}
        for name in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            url = document.get(name)
            if (
                not isinstance(url, str)
                or not url.startswith(issuer + "/")
                or any(c in url for c in "?#")
            ):
                raise PolicyUnavailable
            endpoints[name] = url
        return endpoints

    def begin(self, challenge: Challenge, acr: str | None = None) -> str:
        with httpx.Client(timeout=5, trust_env=False, verify=trusted()) as client:
            endpoint = self.metadata(client)["authorization_endpoint"]
        digest = hashlib.sha256(challenge.verifier.encode()).digest()
        # The provider may still answer with a lower level. The caller checks it.
        essential = {"id_token": {"acr": {"essential": True, "values": [acr]}}}
        query = urlencode(
            dict(
                **({"claims": json.dumps(essential)} if acr else {}),
                client_id=self.settings.client_id,
                response_type="code",
                scope="openid",
                prompt="login",
                redirect_uri=self.settings.callback,
                state=challenge.state,
                nonce=challenge.nonce,
                code_challenge_method="S256",
                code_challenge=base64.urlsafe_b64encode(digest).decode().rstrip("="),
            )
        )
        return endpoint + "?" + query

    def finish(self, challenge: Challenge, code: str) -> Identity:
        with httpx.Client(timeout=5, trust_env=False, verify=trusted()) as client:
            metadata = self.metadata(client)
            response = client.post(
                metadata["token_endpoint"],
                data=dict(
                    client_id=self.settings.client_id,
                    grant_type="authorization_code",
                    redirect_uri=self.settings.callback,
                    code_verifier=challenge.verifier,
                    code=code,
                ),
            )
            if response.status_code in (400, 401):
                raise InvalidLogin
            result = response.raise_for_status().json()
            keys = client.get(metadata["jwks_uri"]).raise_for_status().json()
        try:
            token = result["id_token"]
            header = jwt.get_unverified_header(token)
            kid = header["kid"]
            if not isinstance(kid, str) or not kid or header["alg"] != "RS256":
                raise InvalidLogin
            (key,) = [
                k
                for k in keys["keys"]
                if k.get("kid") == kid
                and k.get("kty") == "RSA"
                and k.get("use", "sig") == "sig"
                and k.get("alg", "RS256") == "RS256"
            ]
            claims = jwt.decode(
                token,
                jwt.PyJWK.from_dict(key),
                algorithms=["RS256"],
                issuer=self.settings.issuer,
                audience=self.settings.client_id,
                options={
                    "require": ["exp", "iat", "iss", "aud", "sub", "nonce"],
                    "strict_aud": True,
                },
            )
            if (
                claims.get("azp", self.settings.client_id) != self.settings.client_id
                or claims["nonce"] != challenge.nonce
                or not claims["sub"]
                or type(claims["exp"]) is not int
                or time.time() >= challenge.expires
            ):
                raise InvalidLogin
            acr, at = claims.get("acr"), claims.get("auth_time")
            return Identity(
                claims["sub"],
                min(claims["exp"], time.time() + 900),
                acr if isinstance(acr, str) else None,
                at if type(at) is int else None,
            )
        except (
            jwt.PyJWTError,
            KeyError,
            TypeError,
            ValueError,
            AttributeError,
            OverflowError,
        ):
            raise InvalidLogin from None
