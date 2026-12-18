# Disposable database rollback rehearsal

Run `python -m tools.release.rehearse` from the repository root with access to a local Docker Engine and the pinned PostgreSQL base image. On a fresh engine, the image build needs registry access. No container publishes a port. Each tenant has its own PostgreSQL container and anonymous data volume with Docker networking disabled.

The command builds two fixture images once and selects the resulting immutable local Docker image IDs for each phase. It seeds two distinct tenant totals, dumps each database table, restores into the candidate, mutates both totals and checks a deliberately failing readiness probe. It then recreates each database from the previous image and dump, queries the restored rows and probes database readiness. The final JSON records the namespace, images, candidate probe results and verified totals. A failed assertion or Docker operation exits nonzero. On normal exit and handled errors, containers and their anonymous volumes are removed. Build results remain in the local Docker cache.

This command exercises a PostgreSQL fixture and a single local Docker principal. A protected release requires independently issued deploy and revert identities, an externally approved manifest, registry digest verification and application-level readiness on the deployed Di-Care stack.
