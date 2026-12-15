"""Match both package managers' CycloneDX inventories to the locked dependencies."""

import csv
import json
import sys
from importlib import metadata
from pathlib import Path

from tools.review.dependencies import packages
from tools.review.gate import GateError


def python_license(name: str, version: str) -> str:
    try:
        dist = metadata.distribution(name)
    except metadata.PackageNotFoundError:
        return "NOASSERTION"
    if dist.version != version:
        raise GateError("installed package differs from lock")
    info = dist.metadata
    classifiers = [
        c.split(" :: ")[-1]
        for c in info.get_all("Classifier", [])
        if c.startswith("License :: ")
    ]
    return (
        (info["License-Expression"] if "License-Expression" in info else "")
        or " | ".join(classifiers)
        or (info["License"] if "License" in info else "")
        or "NOASSERTION"
    )


def write_inventory(directory: Path, root: Path) -> None:
    rows = {}
    for eco, filename in (("PyPI", "python-sbom.json"), ("npm", "npm-sbom.json")):
        bom = json.loads((directory / filename).read_bytes())
        if bom.get("bomFormat") != "CycloneDX":
            raise GateError("missing CycloneDX inventory")
        for component in bom["components"]:
            name = component["name"]
            if group := component.get("group"):
                name = group + "/" + name
            version = component["version"]
            licenses = [
                item.get("expression")
                or item.get("license", {}).get("id")
                or item.get("license", {}).get("name")
                for item in component.get("licenses", [])
            ]
            rows[eco, name, version] = (
                python_license(name, version)
                if eco == "PyPI"
                else " | ".join(filter(None, licenses)) or "NOASSERTION"
            )
    with (directory / "licenses.csv").open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(("ecosystem", "package", "version", "declared licenses"))
        for entry in packages(root):
            pkg = entry["package"]
            assert isinstance(pkg, dict)
            key = (pkg["ecosystem"], pkg["name"], str(entry["version"]))
            if key not in rows:
                raise GateError(f"locked dependency missing from SBOM: {key}")
            writer.writerow((*key, rows[key]))


if __name__ == "__main__":
    write_inventory(Path(sys.argv[1]), Path.cwd())
