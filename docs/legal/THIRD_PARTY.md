# Parts by others

`python -m tools.release.notices` makes this list from the lock files. The licence of each part is inside its package or container.

## In the application container

| Part | Version | Licence |
| --- | --- | --- |
| alembic | 1.20.1 | MIT |
| annotated-doc | 0.0.7 | MIT |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| certifi | 2026.11.20 | MPL-2.0 |
| cffi | 2.1.1 | MIT-0 |
| click | 8.5.1 | BSD-3-Clause |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause |
| fastapi | 0.135.4 | MIT |
| h11 | 0.16.0 | MIT |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpx | 0.28.1 | BSD-3-Clause |
| idna | 3.22 | BSD-3-Clause |
| mako | 1.4.3 | MIT |
| markupsafe | 3.0.4 | BSD-3-Clause |
| psycopg | 3.3.10 | LGPL-3.0-only |
| psycopg-binary | 3.3.10 | LGPL-3.0-only |
| pycparser | 3.12 | BSD-3-Clause |
| pydantic | 2.14.4 | MIT |
| pydantic-core | 2.50.5 | MIT |
| pyjwt | 2.15.1 | MIT |
| sqlalchemy | 2.1.10 | MIT |
| starlette | 1.3.1 | BSD-3-Clause |
| typing-extensions | 4.16.0 | PSF-2.0 |
| typing-inspection | 0.4.5 | MIT |
| uvicorn | 0.34.3 | BSD-3-Clause |

psycopg is under the LGPL. The application uses it unchanged, and you can replace it in the container with another version. certifi is under the MPL, also unchanged. The licence of Di-Care does not limit any right that the licences in this list give you in these parts.

## Containers

These are downloaded from their publishers and not changed. Each also contains parts of a Linux distribution under their own licences.

| Part | Version | Licence |
| --- | --- | --- |
| Caddy, the HTTPS proxy | 2.10.2 | Apache-2.0 |
| Keycloak, the sign-in service | 26.4.7 | Apache-2.0 |
| Node.js, serves the pages | 22.19.0-bookworm-slim | MIT |
| OpenFGA, optional access checks | v1.10.0 | Apache-2.0 |
| PostgreSQL, the database | 18.6 | PostgreSQL |
| Python, runs the application | 3.11.6-slim-bookworm | PSF-2.0 |
| uv, installs the Python parts | 0.11.29 | MIT OR Apache-2.0 |

## Only for building and testing

No part of an installation contains these. The pages that a browser gets contain no code by others.

| Part | Version | Licence |
| --- | --- | --- |
| attrs | 26.1.0 | MIT |
| colorama | 0.4.6 | BSD-3-Clause |
| iniconfig | 2.3.1 | MIT |
| jsonschema | 4.26.0 | MIT |
| jsonschema-specifications | 2025.9.1 | MIT |
| mypy | 1.16.1 | MIT |
| mypy-extensions | 1.2.0 | MIT |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| pathspec | 1.1.1 | MPL-2.0 |
| pluggy | 1.7.0 | MIT |
| pygments | 2.21.0 | BSD-2-Clause |
| pytest | 9.0.3 | MIT |
| referencing | 0.37.0 | MIT |
| rfc3339-validator | 0.1.4 | MIT license |
| rpds-py | 2026.9.1 | MIT |
| ruff | 0.12.2 | MIT |
| six | 1.17.0 | MIT |
| sqlcipher3 | 0.6.5 | Zlib |
| types-jsonschema | 4.26.0.20261006 | Apache-2.0 |
| tzdata | 2026.6 | Apache-2.0 |
| @types/node | 22.15.34 | MIT |
| fsevents | 2.3.2 | MIT |
| playwright | 1.57.0 | Apache-2.0 |
| playwright-core | 1.57.0 | Apache-2.0 |
| prettier | 3.6.2 | MIT |
| typescript | 5.8.3 | Apache-2.0 |
| undici-types | 6.21.0 | MIT |
