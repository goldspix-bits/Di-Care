import time
from unittest.mock import patch

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.identity.oidc import Challenge, Identity, InvalidLogin, Provider, Settings
from app.identity.sessions import Session, Sessions


def test_login_state_and_session_are_single_use() -> None:
    sessions = Sessions()
    challenge = Challenge()
    first = sessions.issue(challenge)
    with pytest.raises(InvalidLogin):
        sessions.consume(first, "wrong")
    assert sessions.consume(first, challenge.state) == challenge
    with pytest.raises(InvalidLogin):
        sessions.consume(first, challenge.state)
    session = Session(Identity("actor", time.time() + 20))
    with pytest.raises(InvalidLogin):
        sessions.issue(session)
    old = sessions.issue(session, first)
    new = sessions.issue(session, old)
    with pytest.raises(InvalidLogin):
        sessions.current(old)
    with pytest.raises(InvalidLogin):
        sessions.issue(session, old)
    with patch("app.identity.sessions.time.time", return_value=session.expires):
        with pytest.raises(InvalidLogin):
            sessions.current(new)


def test_token_proof_requires_correct_signature_issuer_nonce_and_audience() -> None:
    settings = Settings(
        issuer="https://id.example",
        client_id="client",
        origin="https://app.example",
        bindings=(),
    )
    challenge = Challenge()
    provider = Provider(settings)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    now = int(time.time())
    claims: dict[str, object] = dict(
        iss=settings.issuer,
        sub="actor",
        aud="client",
        nonce=challenge.nonce,
        iat=now,
        exp=now + 300,
    )
    token = ""

    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/openid-configuration"):
            return httpx.Response(
                200,
                json=dict(
                    issuer=settings.issuer,
                    token_endpoint=settings.issuer + "/token",
                    authorization_endpoint=settings.issuer + "/login",
                    jwks_uri=settings.issuer + "/keys",
                ),
            )
        if request.url.path == "/token":
            assert challenge.verifier.encode() in request.content
            return httpx.Response(200, json={"id_token": token})
        assert request.url.path == "/keys"
        return httpx.Response(200, json={"keys": [dict(public, kid="test")]})

    def exchange(proof: str) -> Identity:
        nonlocal token
        token = proof
        with patch(
            "app.identity.oidc.httpx.Client",
            return_value=httpx.Client(transport=httpx.MockTransport(reply)),
        ):
            return provider.finish(challenge, "code")

    def signed(payload: dict[str, object]) -> str:
        return jwt.encode(payload, key, algorithm="RS256", headers={"kid": "test"})

    assert exchange(signed(claims)).subject == "actor"
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(InvalidLogin):
        exchange(jwt.encode(claims, other, algorithm="RS256", headers={"kid": "test"}))
    for field, value in (
        ("aud", "wrong"),
        ("iss", "foreign"),
        ("nonce", "different"),
        ("azp", "other"),
        ("exp", now - 1),
    ):
        with pytest.raises(InvalidLogin):
            exchange(signed({**claims, field: value}))
