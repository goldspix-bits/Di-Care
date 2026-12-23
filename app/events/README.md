# Synthetic command receipts

`submit` accepts a verified subject, its server-selected assignment, and a command. Call the service with a dedicated PostgreSQL login that cannot bypass row security. The caller supplies the destination and the verified device identity. Capture without an enrolled device leaves both the device and its sequence empty. The service authorizer must allow `events.submit` and `events.read` for their respective actions.

The command key is unique within an operator. Identical requests in the same principal, site, and entity scope return the original event reference and acceptance time. Reusing the key with changed fields or reusing an operator's device sequence fails. A trusted domain operation can write through the same transaction as a new capture. Observation, receipt, audit, and outbox writes commit together.

`read_receipt` returns only the event reference and acceptance time. Reads and denials by an identifiable principal with a current assignment are audited without the request, response or payload. Expired or unauthenticated identities cannot write scoped audit records.

For a capture service account, grant SELECT and INSERT on `public.command_receipt`, INSERT on `public.event_audit` and `public.event_outbox`, and the base identity and observation privileges needed by the scoped transaction. Keep the migration role separate.

The outbox stores the event reference and destination. A worker with a valid site and entity assignment may read due rows where `delivered_at IS NULL` and `next_try <= clock_timestamp()`. Give that worker SELECT and column-level UPDATE on `attempts`, `next_try` and `delivered_at`. Use the operator, event reference and destination as the downstream deduplication key. This module persists queue entries for a separate delivery worker.
