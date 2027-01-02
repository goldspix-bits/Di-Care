"""List the parts by others, with their licences: python -m tools.release.notices

The versions come from the lock files. A part without a known licence stops the list,
so that somebody looks at it first.
"""

import json
import re
import tomllib
from importlib.metadata import metadata
from pathlib import Path

TARGET = Path("docs/legal/THIRD_PARTY.md")
# What a container of this project is made from, or what an installation starts.
IMAGES = {
    "postgres": ("PostgreSQL, the database", "PostgreSQL"),
    "quay.io/keycloak/keycloak": ("Keycloak, the sign-in service", "Apache-2.0"),
    "caddy": ("Caddy, the HTTPS proxy", "Apache-2.0"),
    "docker.io/openfga/openfga": ("OpenFGA, optional access checks", "Apache-2.0"),
    "python": ("Python, runs the application", "PSF-2.0"),
    "node": ("Node.js, serves the pages", "MIT"),
    "ghcr.io/astral-sh/uv": ("uv, installs the Python parts", "MIT OR Apache-2.0"),
}
# Read by hand: packages that name no short form, or are not installed on each system.
READ = {
    "sqlcipher3": "Zlib",
    "colorama": "BSD-3-Clause",
    "pathspec": "MPL-2.0",
    "tzdata": "Apache-2.0",
}
FILES = ("Dockerfile", "web/Dockerfile", "compose.yaml", "deploy/install/compose.yaml")
IMAGE = re.compile(r"(?:FROM|image:)\s+(?:&\S+\s+)?([a-z][\w./-]*):([\w.-]+)@sha256:")


def licence(name: str) -> str:
    if name in READ:
        return READ[name]
    about = metadata(name).json
    given = str(about.get("license_expression") or about.get("license") or "")
    if not given or "\n" in given or len(given) > 60:
        raise SystemExit(f"Read the licence of {name} and add it to the list")
    return given


def python_parts() -> tuple[dict[str, str], dict[str, str]]:
    locked = tomllib.loads(Path("uv.lock").read_text(encoding="utf-8"))["package"]
    packages = {one["name"]: one for one in locked}
    root = packages.pop("di-care")

    def reach(first: list[dict[str, object]]) -> set[str]:
        found: set[str] = set()
        waiting = [one for one in first]
        while waiting:
            one = waiting.pop()
            name = str(one["name"])
            if name not in found:
                found.add(name)
                extras = one.get("extra") or []
                assert isinstance(extras, list)
                further = list(packages[name].get("dependencies", []))
                for extra in extras:
                    further += packages[name]["optional-dependencies"][extra]
                # The container runs Linux.
                waiting += [
                    one
                    for one in further
                    if one.get("marker") != "sys_platform == 'win32'"
                ]
        return found

    shipped = reach(root["dependencies"])
    versions = {name: str(one["version"]) for name, one in packages.items()}
    return (
        {name: versions[name] for name in sorted(shipped)},
        {name: versions[name] for name in sorted(set(versions) - shipped)},
    )


def web_parts() -> dict[str, tuple[str, str]]:
    lock = json.loads(Path("web/package-lock.json").read_text(encoding="utf-8"))
    return {
        path.removeprefix("node_modules/"): (one["version"], one["license"])
        for path, one in sorted(lock["packages"].items())
        if path
    }


def table(rows: list[tuple[str, str, str]]) -> str:
    return "\n".join(
        ["| Part | Version | Licence |", "| --- | --- | --- |"]
        + [f"| {name} | {version} | {terms} |" for name, version, terms in rows]
    )


def notices() -> str:
    shipped, tools = python_parts()
    images = {
        (IMAGES[name], version)
        for file in FILES
        for name, version in IMAGE.findall(Path(file).read_text(encoding="utf-8"))
    }
    return f"""# Parts by others

`python -m tools.release.notices` makes this list from the lock files. The licence of each part is inside its package or container.

## In the application container

{table([(n, v, licence(n)) for n, v in shipped.items()])}

psycopg is under the LGPL. The application uses it unchanged, and you can replace it in the container with another version. certifi is under the MPL, also unchanged. The licence of Di-Care does not limit any right that the licences in this list give you in these parts.

## Containers

These are downloaded from their publishers and not changed. Each also contains parts of a Linux distribution under their own licences.

{table([(about, version, terms) for (about, terms), version in sorted(images)])}

## Only for building and testing

No part of an installation contains these. The pages that a browser gets contain no code by others.

{table([(n, v, licence(n)) for n, v in tools.items()] + [(n, v, terms) for n, (v, terms) in web_parts().items()])}
"""


if __name__ == "__main__":
    TARGET.write_text(notices(), encoding="utf-8", newline="\n")
    print(f"Wrote {TARGET}.")
