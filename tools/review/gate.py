"""Offline checks. A protected caller supplies the scope and authenticated receipt."""

import argparse
import json
import re
import subprocess
from pathlib import Path


class GateError(ValueError):
    pass


def verify_scope(paths: list[str], allowed: list[str]) -> None:
    if not paths or not allowed:
        raise GateError("empty diff or scope")
    for path in paths:
        if not any(
            path.startswith(rule) if rule.endswith("/") else path == rule
            for rule in allowed
        ):
            raise GateError("changed path outside authorized scope")


def verify_receipt(
    receipt: object, base: str, head: str, digest: str, reviewer: str, builder: str
) -> None:
    if not all(re.fullmatch("[0-9a-f]{40}", sha) for sha in (base, head)):
        raise GateError("invalid revision")
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise GateError("invalid evidence digest")
    if not builder.strip() or not reviewer.strip() or builder == reviewer:
        raise GateError("independent reviewer required")
    expected = dict(
        base=base, head=head, digest=digest, reviewer=reviewer, decision="PASS"
    )
    if not isinstance(receipt, dict) or any(
        receipt.get(k) != v for k, v in expected.items()
    ):
        raise GateError("review receipt does not match this candidate and evidence")


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], check=True, stdout=subprocess.PIPE).stdout


def inspect_diff(base: str, head: str, allowed: list[str]) -> None:
    if not all(re.fullmatch("[0-9a-f]{40}", sha) for sha in (base, head)):
        raise GateError("invalid revision")
    git("merge-base", "--is-ancestor", base, head)
    names = git("diff", "--no-renames", "--name-only", "-z", base, head)
    paths = [path.decode() for path in names.split(b"\0") if path]
    verify_scope(paths, allowed)
    for path in paths:
        tree = git("ls-tree", "-z", head, "--", f":(literal){path}")
        if not tree:
            if path.startswith("tests/") or path.endswith(".test.ts"):
                raise GateError("previous test file missing")
            continue
        mode, kind, oid = tree.split(b"\t", 1)[0].split()
        if kind != b"blob" or mode not in (b"100644", b"100755"):
            raise GateError("changed path requires regular file content")
        if b"REDACTION_" + b"SENTINEL" in git("cat-file", "blob", oid.decode()):
            raise GateError("redaction sentinel found")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("diff", "receipt"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--base", required=True)
        cmd.add_argument("--head", required=True)
        if name == "diff":
            cmd.add_argument("--allow", action="append", required=True)
        else:
            cmd.add_argument("--file", type=Path, required=True)
            for field in ("digest", "reviewer", "builder"):
                cmd.add_argument("--" + field, required=True)
    args = parser.parse_args()
    if args.command == "diff":
        inspect_diff(args.base, args.head, args.allow)
    else:
        verify_receipt(
            json.loads(args.file.read_bytes()),
            args.base,
            args.head,
            args.digest,
            args.reviewer,
            args.builder,
        )


if __name__ == "__main__":
    main()
