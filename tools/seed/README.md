# Disposable development services

Run `docker compose up --build --wait` from the repository root. The API is
at `http://127.0.0.1:8000` and OIDC discovery is at
`http://127.0.0.1:8080/realms/di-care-demo/.well-known/openid-configuration`.
Set `DI_CARE_API_PORT` or `DI_CARE_OIDC_PORT` to use different ports. Set them in the
environment or in a local copy of `.env.example` named `.env`. PostgreSQL,
OpenFGA and the worker are accessible on the Compose network. Within that
network the worker exposes `http://worker:8001/ready`, OpenFGA HTTP runs at
`http://openfga:8080` and PostgreSQL listens at `postgres:5432`. The API and
worker expose `/health` for liveness and `/ready` for dependency checks.

Run `docker compose run --build --rm seed` to install the demo database rows
and OpenFGA grants. Rerun the command to repair missing fixture rows or grants.
Two named demo logins are imported automatically during first startup.

| Login | Fixture password | Operator |
| --- | --- | --- |
| avery.demo | demo-login-avery | operator-a |
| blair.demo | demo-login-blair | operator-b |

Avery also has a one-time code (TOTP, SHA-1, six digits, 30 seconds) with the
fixture secret `synthetic-otp-avery`. A client that asks for the `mfa` level gets
the second step. Blair has no second factor and cannot enrol one.

Use the public OIDC client `di-care-local` with authorization code, S256 PKCE
and redirect `http://127.0.0.1:8765/callback`. The OpenFGA seed prints the store
and model IDs. Both operators have `site-1` and `patient-1`. At operator-a,
site-1 contains `entity-1` and `entity-2`, with a direct grant for Avery on
entity-1 only. These fixture relationships support local integration testing.

This Compose project uses local synthetic credentials and development settings.
To discard the project database and reset the realm, model, and fixtures, run
`docker compose down --volumes`. For a separate test namespace, run
`uv run --frozen python -m tools.ci check --suite integration`. The command
allocates its own project and ports, then removes its containers and volume.
