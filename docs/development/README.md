# Local development

Install the toolchain below and run the commands from the repository root.

| Tool | Tested version |
| --- | --- |
| CPython | 3.11.6 |
| uv | 0.11.29 |
| Node.js | 22.19.0 |
| npm | 10.9.3 |

Python and npm dependencies, including transitive dependencies, are recorded
in `uv.lock` and `web/package-lock.json`. To reproduce the install in a fresh
checkout, run:

```sh
uv sync --frozen
npm ci --prefix web
```

Use `npm.cmd` in Windows PowerShell if its execution policy blocks
`npm.ps1`. If `uv` selects a different interpreter, pass the Python
3.11.6 executable to `uv sync --frozen --python`.

Run the local API on loopback:

```sh
uv run --frozen uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Send `GET http://127.0.0.1:8000/health`. It returns HTTP 200 with
`{"status":"ok"}`. The endpoint reports liveness for this process.

## Checks

```sh
uv run --frozen python -m tools.ci check --suite static
uv run --frozen python -m tools.ci check --suite focused --component bootstrap
uv run --frozen python -m tools.ci check --suite impacted --base <base-sha>
uv run --frozen python -m tools.ci check --suite regression
```

- Static checks dependency lock consistency, Python formatting, lint and
  types, and TypeScript formatting and compiler checks.
- Focused runs a named component directory under `tests/components/` plus
  its registered web directory, when present. The bootstrap web checks live
  under `web/src/health/`.
- Impacted accepts the full SHA of the comparison commit in the ancestry of
  HEAD. It considers tracked changes and untracked source files, selects the
  associated component for component-local Python test changes, and runs all
  components for shared code or dependency changes. A comparison with no
  selected tests exits with an error.
- Regression runs every component, additional Python tests under `tests/`,
  and every `*.test.ts` under `web/src/`.

The test dispatcher fails for an unknown selector, an empty required
collection, skipped tests, or a failed check. `integration` and `browser`
are reserved for explicitly registered service commands. A suite is
unavailable until an argv tuple is registered in `tools/ci/service_jobs.py`.
Commands run from the repository root and must return a nonzero status if a
required service or test is missing or fails.

Keep local npm modules and Python environments out of commits. On dependency
changes, regenerate the appropriate lock and verify the frozen install and
static and regression checks in a fresh checkout.
