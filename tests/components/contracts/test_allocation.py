import json
import subprocess
import time
from pathlib import Path

import pytest

from tools.contracts.migrations import openssh_environment, verify_lease


def test_signed_allocation_is_bound_to_checkout_and_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Use a disposable repository so detached CI checkouts exercise branch binding too.
    subprocess.run(["git", "init", "-b", "feature"], cwd=tmp_path, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "--allow-empty",
            "-m",
            "fixture",
        ],
        cwd=tmp_path,
        check=True,
    )
    monkeypatch.setattr("tools.contracts.migrations.ROOT", tmp_path)
    key = tmp_path / "key"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
        check=True,
        env=openssh_environment(),
    )
    trust = tmp_path / "allowed"
    trust.write_text("migration-coordinator " + key.with_suffix(".pub").read_text())
    monkeypatch.setenv("MIGRATION_ALLOWED_SIGNERS", str(trust))
    lease = tmp_path / "lease"
    signature = tmp_path / "lease.sig"
    claims = {
        "branch": "feature",
        "revision": "0003",
        "expires": int(time.time()) + 300,
        "base": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True
        ).strip(),
    }

    def sign() -> None:
        signature.unlink(missing_ok=True)
        lease.write_text(json.dumps(claims))
        subprocess.run(
            [
                "ssh-keygen",
                "-Y",
                "sign",
                "-f",
                str(key),
                "-n",
                "di-care-migration-v1",
                str(lease),
            ],
            env=openssh_environment(),
            check=True,
        )

    sign()
    verify_lease(lease, signature, "0003")
    with pytest.raises(ValueError, match="scope"):
        verify_lease(lease, signature, "0004")
    lease.write_text("{}")
    with pytest.raises(subprocess.CalledProcessError):
        verify_lease(lease, signature, "0003")
    claims["expires"] = 1
    sign()
    with pytest.raises(ValueError, match="expired"):
        verify_lease(lease, signature, "0003")
