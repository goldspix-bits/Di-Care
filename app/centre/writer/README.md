# Loop holds and writer contact

A hold stops every new session on its water loop. The designated writer is the one device that records readings for a loop. When the server has not heard from it, a hold may exist that nobody else can see, so the loop is `unknown` and no session can start. Running sessions are never affected, and can always be ended.

The database enforces both rules when a session starts, whichever code asks. `GET /api/v1/stations` shows the same state.

| Route | Purpose |
| --- | --- |
| `POST /api/v1/loops/{loop_id}/holds` | Report a hold. Send an `Idempotency-Key`, which becomes `hold_id`. Any chairside device may report one. |
| `POST /api/v1/loops/{loop_id}/contact` | Renew the writer's lease. Only the designated device can. |

There is no release route. A normal reading, renewed contact or an empty queue never clears a hold. Closing one needs an accepted release event, which arrives with a later feature.

## Contact

- The lease lasts 30 seconds on the server's clock. Report every 10 seconds.
- `pending` counts what the server cannot know about this loop yet. Anything above zero ends the lease at once.
- `sequence` must rise with every report, so a delayed one cannot renew the lease. An old one gives 409 `stale_contact`.
- `holds` lists the holds that the device still shows. `released` in the answer names those that were closed.
- Another device gets 409 `writer_not_designated`.

**A gap remains.** A hold saved just after a device lost its connection is unknown to the server until the lease ends, at most 30 seconds later. The site procedure has to cover that time. Decide it before any use with patients.

## Setup

Apply migration 0015, then give the runtime login:

- SELECT and INSERT on `loop_hold`
- SELECT and UPDATE `(sequence, pending)` on `writer_contact`

Grant SELECT on both together with the upgrade. Until then every start fails.

The upgrade designates no writer, so existing loops behave as before. To designate one, the database owner inserts a row into `writer_contact` with the scope, `loop_id` and `device_id`. The loop is `unknown` until that device reports. To replace a device, update `device_id`. This also ends the old lease.

`device_id` is what the device claims. The signed-in person is verified, but the device is not enrolled yet.

The downgrade is refused while a hold or a designated writer exists. Repair forward, or restore a snapshot.
