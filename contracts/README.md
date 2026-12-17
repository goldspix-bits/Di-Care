# Wire contracts

Run `python -m tools.contracts.generate` from the checkout after installing the locked Python and web dependencies. Use `--check` for drift and `--baseline path/to/previous/openapi.json` to compare against the published schema. The contract owner reviews changes to schemas, generated clients and migrations together. Planned operations appear as metadata and have no registered handler.

Event scope, author, receipt time and origin are server-assigned. A validated envelope describes an accepted observation. It conveys no authority to write to a tenant. Field errors contain field names and exclude submitted values.

The migration owner allocates a revision from the latest integrated head using `python -m tools.contracts.migrations "description" --lease lease.json --signature lease.json.sig` and serializes integration. Set `DATABASE_URL` to a disposable PostgreSQL database using the `postgresql+psycopg` driver. Run `python -m tools.contracts.check_database` to exercise empty and prior-revision upgrades and rollback. Use `alembic upgrade head` to apply the chain.

The trusted coordinator issues at most one live allocation for each revision. It signs the exact JSON bytes containing the public base commit (`base`), destination branch (`branch`), zero-padded `revision`, and Unix expiry in seconds (`expires`) using OpenSSH namespace `di-care-migration-v1`. The runner provisions `MIGRATION_ALLOWED_SIGNERS` independently with the public key for principal `migration-coordinator`. Keep leases, signatures and signing keys outside the checkout. A stale local allocation lock may be removed after verifying the previous allocator has stopped.

Event occurrence and receipt timestamps use calendar-valid RFC 3339 UTC with uppercase T and Z. Consumers validating the schemas must enable date-time format checks.
