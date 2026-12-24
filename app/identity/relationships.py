"""Confirm each role with the relationship service. Fail closed on any doubt."""

import os
from collections.abc import Set
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.identity.access import Binding, FixedRoles, PolicyUnavailable
from app.identity.trust import trusted

# One relationship: the person, the role and the scope it covers.
Tuple = tuple[str, str, str]


class Relationships(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str
    store: str = Field(pattern=r"^[A-Za-z0-9]+$")
    # The exact model that was tested. The newest one is never picked silently.
    model: str = Field(pattern=r"^[A-Za-z0-9]+$")

    @property
    def encrypted(self) -> bool:
        return urlsplit(self.url).scheme == "https"


def connect(timeout: float = 2) -> httpx.Client:
    token = os.getenv("OPENFGA_API_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx.Client(
        timeout=timeout, trust_env=False, headers=headers, verify=trusted()
    )


class RelationshipPolicy:
    """The fixed roles decide which actions a role has. The service confirms the role."""

    def __init__(
        self,
        settings: Relationships,
        client: httpx.Client | None = None,
        roles: FixedRoles | None = None,
    ) -> None:
        self.settings = settings
        self.model = settings.model
        self._client = client or connect()
        self._roles = roles or FixedRoles()

    def allows(self, binding: Binding, action: str) -> bool:
        if not self._roles.allows(binding, action):
            return False
        scope = binding.scope
        try:
            response = self._client.post(
                f"{self.settings.url}/stores/{self.settings.store}/check",
                json={
                    "authorization_model_id": self.model,
                    "tuple_key": {
                        "user": f"user:{scope.operator_id}/{scope.principal_id}",
                        "relation": binding.role,
                        "object": f"scope:{scope.operator_id}/{scope.site_id}"
                        f"/{scope.entity_id or 'site'}",
                    },
                    # A removed relationship must not linger in a cache.
                    "consistency": "HIGHER_CONSISTENCY",
                },
            )
            result = response.json() if response.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            raise PolicyUnavailable from None
        allowed = result.get("allowed") if isinstance(result, dict) else None
        if not isinstance(allowed, bool):
            raise PolicyUnavailable
        return allowed


def plan(wanted: Set[Tuple], found: Set[Tuple]) -> tuple[list[Tuple], list[Tuple]]:
    """What to write and what to delete, in a stable order."""
    return sorted(wanted - found), sorted(found - wanted)
