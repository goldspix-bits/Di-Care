"""Target supplied by the trusted job runner for one local Docker rehearsal."""

import re
from dataclasses import dataclass

_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_NAMESPACE = re.compile(r"di-rehearsal-[a-z0-9][a-z0-9-]{0,31}")


def validate_namespace(namespace: str) -> None:
    if not _NAMESPACE.fullmatch(namespace):
        raise ValueError("Invalid rehearsal namespace")


@dataclass(frozen=True)
class RehearsalTarget:
    namespace: str
    candidate: str
    previous: str | None

    def __post_init__(self) -> None:
        validate_namespace(self.namespace)
        if not _DIGEST.fullmatch(self.candidate) or (
            self.previous is not None and not _DIGEST.fullmatch(self.previous)
        ):
            raise ValueError("Expected an immutable image digest")

    def for_deploy(self, namespace: str, digest: str) -> str:
        if (namespace, digest) != (self.namespace, self.candidate):
            raise ValueError("Deployment target does not match the job")
        return digest

    def for_rollback(self, namespace: str, digest: str) -> str:
        if self.previous is None or (namespace, digest) != (
            self.namespace,
            self.previous,
        ):
            raise ValueError("Rollback target does not match the job")
        return digest
