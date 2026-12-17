"""Export integer measurements for a single synthetic evaluation run."""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import BinaryIO

UUID4 = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)
MAX_CASES = 4096


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def record(raw: bytes, keys: set[str]) -> dict[str, object]:
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
    if not isinstance(data, dict) or data.keys() != keys:
        raise ValueError
    return data


def matches(value: object, pattern: re.Pattern[str]) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def collect(challenge: BinaryIO, stream: BinaryIO) -> dict[str, object]:
    raw = challenge.read(256 * 1024 + 1)
    if len(raw) > 256 * 1024:
        raise ValueError
    context = record(raw, {"version", "run", "revision", "image", "cases"})
    cases = context.pop("cases")
    if (
        type(context["version"]) is not int
        or context["version"] != 1
        or not matches(context["run"], UUID4)
        or not matches(context["revision"], re.compile("[0-9a-f]{40}"))
        or not matches(context["image"], re.compile("[0-9a-f]{64}"))
        or not isinstance(cases, list)
        or not 1 <= len(cases) <= MAX_CASES
        or not all(matches(case, UUID4) for case in cases)
        or len(set(cases)) != len(cases)
    ):
        raise ValueError

    remaining = set(cases)
    observations = {}
    while line := stream.readline(1025):
        if len(line) > 1024:
            raise ValueError
        row = record(line, {"run", "case", "value"})
        case = row["case"]
        value = row["value"]
        if (
            row["run"] != context["run"]
            or not isinstance(case, str)
            or case not in remaining
            or type(value) is not int
            or not -(2**31) <= value < 2**31
        ):
            raise ValueError
        remaining.remove(case)
        observations[case] = row
    if remaining:
        raise ValueError
    return {**context, "observations": [observations[case] for case in cases]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("challenge", type=Path)
    options = parser.parse_args()
    try:
        with options.challenge.open("rb") as challenge:
            output = collect(challenge, sys.stdin.buffer)
    except (ValueError, OSError, RecursionError):
        print("Invalid evaluation input.", file=sys.stderr)
        return 1
    print(json.dumps(output, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
