"""Fail closed on OSV findings or unavailable results for either dependency lock."""

import json
import tomllib
from pathlib import Path
from urllib.request import Request, urlopen

from tools.review.gate import GateError


def packages(root: Path) -> list[dict[str, object]]:
    dependencies = []
    lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    for pkg in lock["package"]:
        if pkg["source"] == {"virtual": "."}:
            continue
        if pkg["source"] != {"registry": "https://pypi.org/simple"}:
            raise GateError("cannot audit non-registry Python dependency")
        dependencies.append(("PyPI", pkg["name"], pkg["version"]))
    npm = json.loads((root / "web/package-lock.json").read_bytes())
    for path, pkg in npm["packages"].items():
        if path:
            if not pkg.get("resolved", "").startswith("https://registry.npmjs.org/"):
                raise GateError("cannot audit non-registry npm dependency")
            dependencies.append(
                (
                    "npm",
                    pkg.get("name", path.rsplit("node_modules/", 1)[-1]),
                    pkg["version"],
                )
            )
    if {eco for eco, _, _ in dependencies} != {"PyPI", "npm"}:
        raise GateError("dependency inventory missing")
    return [
        {"package": {"ecosystem": eco, "name": name}, "version": version}
        for eco, name, version in sorted(set(dependencies))
    ]


def check_results(queries: list[dict[str, object]], response: object) -> None:
    if not isinstance(response, dict) or not isinstance(response.get("results"), list):
        raise GateError("missing advisory results")
    results = response["results"]
    if len(results) != len(queries):
        raise GateError("incomplete advisory results")
    findings = []
    for query, item in zip(queries, results, strict=True):
        if item == {}:
            continue
        if (
            not isinstance(item, dict)
            or set(item) != {"vulns"}
            or not isinstance(item["vulns"], list)
        ):
            raise GateError("invalid advisory result")
        for vuln in item["vulns"]:
            findings.append(f"{query}: {vuln['id']}")
    if findings:
        raise GateError("dependency advisories found:\n" + "\n".join(findings))


def main() -> None:
    queries = packages(Path.cwd())
    for pos in range(0, len(queries), 500):
        batch = queries[pos : pos + 500]
        request = Request(
            "https://api.osv.dev/v1/querybatch",
            data=json.dumps({"queries": batch}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(request, timeout=45) as stream:
            check_results(batch, json.load(stream))
    print(f"Checked {len(queries)} locked package versions")


if __name__ == "__main__":
    main()
