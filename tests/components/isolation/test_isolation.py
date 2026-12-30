"""The two proofs name some exceptions. Each has to exist, and stay an exception."""

import importlib.util
from pathlib import Path
from types import ModuleType

from sqlalchemy import create_engine

from app.identity.oidc import Settings
from app.identity.routes import create_identity_app


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(f"{name}.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_only_pages_about_the_own_sign_in_are_left_out() -> None:
    settings = Settings(
        issuer="https://id.example",
        client_id="demo",
        origin="https://app.example",
        bindings=(),
    )
    app = create_identity_app(settings, create_engine("sqlite://"))
    own = load("verify_pages").OWN
    assert own < app.openapi()["paths"].keys()
    assert all(path.startswith(("/api/v1/auth/", "/api/v1/me/")) for path in own)


def test_only_tables_about_the_place_itself_show_more_than_one_entity() -> None:
    text = Path("db/migrations/identity/0003.sql").read_text(encoding="utf-8")
    for name in load("verify_postgres").WIDER:
        assert f"CREATE TABLE public.{name} (" in text
