# Competing claims

Keeps every report about the use of a labelled dialyzer, also when two of them cannot both be right. A device that was offline sends its uses here.

| Route | Purpose |
| --- | --- |
| `POST /api/v1/sessions/{session_id}/claims` | Report a use that already happened |
| `GET /api/v1/disputes` | Open disputes with their claims, the oldest first |

The body is the same as for [recording a use](../issue/README.md). `serial_version` is the version that the device had seen. Send an `Idempotency-Key`, and repeat the identical request with it after a timeout. `If-Match` is not needed, because the session may have ended since.

Chairside screens use `/uses`. It refuses a unit that may not be used, so the person can take another one. Use `/claims` only when that choice is over.

## Result

- `accepted`: all rules for a use are met. It is recorded with its stock movements, as with `/uses`.
- `contested`: the report competes with another record. It is saved as evidence, no stock moves, and the unit is `HELD`. This is a success, so do not send it again.

`reason` says why a claim is contested:

| Reason | Meaning |
| --- | --- |
| `serial_changed`, `serial_in_use` | Somebody else used the unit after the device last saw it |
| `serial_unavailable` | The unit is already held or discarded |
| `uses_exhausted` | The unit had reached its limit |
| `release_missing`, `reuse_not_approved` | The unit was not released for another use |
| `wrong_patient` | The unit belongs to another patient |
| `use_already_recorded` | The session already has another use |
| `session_not_delivered` | The session was cancelled or missed |

Other codes mean that the report itself cannot be right, such as `unknown_serial` or `time_in_future`. Nothing is saved then. Keep the report on the device and show it to a person.

## Disputes

There is one open dispute for each contested version of a unit. Later claims join it. It also lists the use that was accepted earlier, which is now in doubt. Nothing is deleted or changed.

A held unit cannot be used. Sessions can still end. The Dialyzers screen lists every open dispute with its reports.

The only way out for the unit is to [discard](../reuse/README.md) it. Its dispute then shows `discarded` and stays on record, because the reports still compete. **Known gap:** nobody can release a disputed unit for another use, or decide which report is right.

## Setup

Apply migration 0018. **Before anybody records a use**, give the runtime login SELECT and INSERT on `serial_claim`, `dispute` and `dispute_member`. Without them, every use fails.

The upgrade adds an accepted claim for each earlier use. The downgrade is refused once a contested claim exists. Repair forward, or restore a snapshot.
