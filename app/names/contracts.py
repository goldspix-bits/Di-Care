"""Wire contract for names, version 1."""

from typing import Literal
from uuid import UUID

from app.sessions.contracts import Model

CONTRACT_VERSION = "1.0.0"


class NamedPerson(Model):
    person_id: UUID
    name: str
    role: str


class NamedAsset(Model):
    asset_id: UUID
    kind: Literal["station", "loop", "meter", "machine"]
    name: str


class Names(Model):
    """Only of this place. Whoever or whatever has no name is left out."""

    people: tuple[NamedPerson, ...]
    assets: tuple[NamedAsset, ...]
