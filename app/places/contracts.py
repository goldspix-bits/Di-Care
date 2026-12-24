"""Wire contract for places, their names and their look, version 1."""

import base64
import binascii
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.sessions.contracts import CommandReceipt, Model, Reason

CONTRACT_VERSION = "1.0.0"
LARGEST = 100_000

Code = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")]
PlaceName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
]
BrandName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)
]


def readable_under_white(colour: str) -> bool:
    """White text needs a contrast of 4.5 to 1, as WCAG asks for normal text."""
    parts = [int(colour[n : n + 2], 16) / 255 for n in (1, 3, 5)]
    red, green, blue = (
        p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts
    )
    return 1.05 / (0.2126 * red + 0.7152 * green + 0.0722 * blue + 0.05) >= 4.5


class NewSite(Model):
    """`code` is also the `site_code` of the roster files of this site."""

    code: Code
    region_code: Code
    timezone: Annotated[str, Field(min_length=1, max_length=64)]


class PlaceRequest(Model):
    """A new site, a new billing entity or both. Leave out `site` for the same site."""

    requested_at: AwareDatetime
    place_name: PlaceName
    site: NewSite | None = None
    entity: Literal["same", "new", "none"]
    entity_code: Code | None = None
    reason: Reason

    @model_validator(mode="after")
    def check_new(self) -> "PlaceRequest":
        if (self.entity == "new") != (self.entity_code is not None):
            raise ValueError("A new entity needs its code")
        if self.site is None and self.entity != "new":
            raise ValueError("Something has to be new")
        return self


class PlaceDecision(Model):
    """Needs a proof for `access.decide` on `place/{request_id}`."""

    decided_at: AwareDatetime
    verdict: Literal["approve", "reject"]
    reason: Reason
    proof_id: UUID


class Look(Model):
    place_name: PlaceName
    brand_name: BrandName
    # The background of the header, behind white text.
    colour: Annotated[str, Field(pattern=r"^#[0-9a-f]{6}$")]
    # A PNG picture of at most 100 kB, in base64.
    logo: Annotated[str, Field(max_length=140_000)] | None = None

    @field_validator("colour")
    @classmethod
    def check_contrast(cls, value: str) -> str:
        if not readable_under_white(value):
            raise ValueError("White text is hard to read on this colour")
        return value

    @field_validator("logo")
    @classmethod
    def check_picture(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            picture = base64.b64decode(value, validate=True)
        except binascii.Error as exc:
            raise ValueError("Not base64") from exc
        if not picture.startswith(b"\x89PNG\r\n\x1a\n") or len(picture) > LARGEST:
            raise ValueError("Use a PNG picture of at most 100 kB")
        return value


class SettingsChange(Model):
    """`base_revision` is the revision that was seen, or 0 if there was none."""

    changed_at: AwareDatetime
    base_revision: Annotated[int, Field(ge=0)]
    look: Look


class SettingsRestore(Model):
    changed_at: AwareDatetime
    base_revision: Annotated[int, Field(ge=1)]
    revision: Annotated[int, Field(ge=1)]


class SettingsRevision(Model):
    revision: int
    place_name: str
    brand_name: str
    colour: str
    logo: str | None
    restored_from: int | None
    changed_by: UUID
    changed_at: datetime


class OpenPlace(Model):
    request_id: UUID
    place_name: str
    site_code: str | None
    region_code: str | None
    timezone: str | None
    entity: Literal["same", "new", "none"]
    entity_code: str | None
    reason: str
    requested_by: UUID
    requested_at: datetime


class PlaceView(Model):
    """The newest revision first, at most 20."""

    revisions: tuple[SettingsRevision, ...]
    requests: tuple[OpenPlace, ...]


class PlaceResult(Model):
    receipt: CommandReceipt


class NamedPlace(Model):
    """Where the signed-in person works. Names are null until somebody sets them."""

    operator_id: UUID
    site_id: UUID
    entity_id: UUID | None
    site_code: str
    entity_code: str | None
    place_name: str | None
    brand_name: str | None
    colour: str | None
    logo: str | None
