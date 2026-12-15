#!/usr/bin/env bash
set -euo pipefail
bin="$(mktemp -d)"
inventory="$RUNNER_TEMP/inventory"
mkdir "$inventory"

fetch() {
    curl --fail --silent --show-error --location "$1" --output "$bin/archive"
    echo "$2  $bin/archive" | sha256sum --check --status
    tar -xzf "$bin/archive" -C "$bin" "$3"
}
fetch https://github.com/gitleaks/gitleaks/releases/download/v8.24.3/gitleaks_8.24.3_linux_x64.tar.gz \
    9991e0b2903da4c8f6122b5c3186448b927a5da4deef1fe45271c3793f4ee29c gitleaks

printf '[extend]\nuseDefault = true\n' > "$bin/scan.toml"
touch "$bin/ignore"
"$bin/gitleaks" git --config "$bin/scan.toml" --gitleaks-ignore-path "$bin/ignore" \
    --ignore-gitleaks-allow --redact=100 --log-opts="$BASE..$GITHUB_SHA" .

"$bin/gitleaks" dir --config "$bin/scan.toml" --gitleaks-ignore-path "$bin/ignore" \
    --ignore-gitleaks-allow --redact=100 .

# Read wheel metadata and npm manifests without running application or package scripts.
python -m pip install 'uv==0.11.29'
uv sync --frozen --no-build --python "$(command -v python)"
npm ci --prefix web --ignore-scripts --no-audit
uv export --frozen --format cyclonedx1.5 --quiet --output-file "$inventory/python-sbom.json"
npm sbom --prefix web --package-lock-only --sbom-format=cyclonedx > "$inventory/npm-sbom.json"
uv run --frozen python -m tools.review.inventory "$inventory"
