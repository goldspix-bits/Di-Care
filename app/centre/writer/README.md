# Loop holds and writer contact

A hold stops every new session on its water loop. The designated writer is the one device that records readings for a loop. When the server has not heard from it, a hold may exist that nobody else can see, so the loop is `unknown` and no session can start. Running sessions are never affected, and can always be ended.

The database enforces both rules when a session starts, whichever code asks. `GET /api/v1/stations` shows the same state.

| Route | Purpose |
| --- | --- |
| `POST /api/v1/loops/{loop_id}/holds` | Report a hold. Send an `Idempotency-Key`, which becomes `hold_id`. Any chairside device may report one. |
| `POST /api/v1/loops/{loop_id}/contact` | Renew the writer's lease. Only the designated device can. |

A hold can name the `centre` of its device. If the person is signed in to another centre, it gives 409 `other_centre`, and the device keeps the hold until it is back. `recorded_by` names who read the meter. That person, the person who sent the hold and anybody they covered for cannot release the loop. A cover that ended up to a month before counts too, because the clock of a device can be wrong. If a device names a reader only after the release, and that person had released the loop, the hold is open again. If a device names several readers, at once or when it sends the hold again, none of them can.

A normal reading, renewed contact or an empty queue never clears a hold. Only a release does. See [readings and release](../readings/README.md).

## Contact

- The lease lasts 30 seconds on the server's clock. Report every 10 seconds.
- `pending` counts what the server cannot know about this loop yet. Anything above zero ends the lease at once.
- Report twice each time. The first answer gives `contact_at`. Count again what waits, and send the second report with that time as `last_contact`. The lease ends 30 seconds after that time, however late the second report arrives. A report without it changes no lease.
- `sequence` must rise with every report. An old one gives 409 `stale_contact`.
- `proof` is a secret that only the designated device knows. Without the right one, the report gives 409 `writer_not_proven` and changes nothing.
- A revoked device gets 409 `device_revoked`. Its last lease ends within 30 seconds.
- `holds` lists the holds that the device still shows. `released` in the answer names those that were closed.
- Another device gets 409 `writer_not_designated`.

**A gap remains.** A hold saved just after a device lost its connection is unknown to the server until the lease ends, at most 30 seconds later. The site procedure has to cover that time. Decide it before any use with patients.

## Setup

Apply migration 0015, then give the runtime login:

- SELECT and INSERT on `loop_hold`
- SELECT and UPDATE `(sequence, pending)` on `writer_contact`

Grant SELECT on both together with the upgrade. Until then every start fails.

The upgrade designates no writer, so existing loops behave as before. To designate one, the database owner inserts a row into `writer_contact` with the scope, `loop_id`, `device_id` and `proof_hash`. The last one is the SHA-256 of the device's secret, in hexadecimal. The loop is `unknown` until that device reports. To replace a device, update `device_id` and `proof_hash`. This also ends the old lease.

Migration 0049 added `proof_hash`. A writer from before it has none, so its loop stays `unknown` until the owner registers one. The runtime login also needs SELECT on `sync_device`.

The downgrade is refused while a hold or a designated writer exists. Repair forward, or restore a snapshot.
