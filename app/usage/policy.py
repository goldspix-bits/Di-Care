"""Where reports go and what the configuration says about them."""

import os
from collections.abc import Mapping
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, field_validator

# The address of the project. While there is none, no release sends anything.
DESTINATION: str | None = None
DeploymentType = Literal["managed", "self_hosted"]


class UsagePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    # None leaves the choice to an administrator on the screen.
    reporting: Literal["on", "off"] | None = None
    destination: str | None = DESTINATION
    deployment_type: DeploymentType = "self_hosted"

    @field_validator("destination")
    @classmethod
    def private_line(cls, value: str | None) -> str | None:
        if value is None:
            return None
        url = urlsplit(value)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.query
            or url.fragment
        ):
            raise ValueError("Use a plain https address")
        return value

    @property
    def wanted(self) -> bool | None:
        return None if self.reporting is None else self.reporting == "on"


def load(env: Mapping[str, str] = os.environ) -> UsagePolicy:
    """A wrong value stops the start. It must never count as consent."""
    names = {
        "DI_CARE_USAGE_REPORTING": "reporting",
        "DI_CARE_USAGE_URL": "destination",
        "DI_CARE_DEPLOYMENT_TYPE": "deployment_type",
    }
    return UsagePolicy.model_validate(
        {field: env[name] for name, field in names.items() if env.get(name)}
    )
