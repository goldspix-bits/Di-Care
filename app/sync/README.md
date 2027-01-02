# Device replay

Accepts what a device recorded without a connection. Nothing is lost, and nothing counts twice.

| Route | Purpose |
| --- | --- |
| `POST /api/v1/devices/{device_id}/sync` | Send up to 50 events, in the order of their sequence |
| `POST /api/v1/devices/{device_id}/enrol` | Register a device (manager) |
| `POST /api/v1/devices/{device_id}/revoke` | Stop a device for good (manager) |
| `GET /api/v1/devices` | All devices, and what waits in quarantine (manager) |
| `GET /api/v1/devices/{device_id}/copy` | Running and booked sessions, kits, lots, usable dialyzers, stations and meters, to work without a connection |
| `GET /api/v1/sync/quarantine` | Events that a person has to look at (manager) |

Enrol and revoke need an `Idempotency-Key`. In a batch, each event brings its own.

## Events

An event is a `use` of a dialyzer, a `reading` or a `hold`. The device gives it a `sequence` and an `event_id`, which never change. A release always needs the server, so it is no event.

| Status | Meaning |
| --- | --- |
| `accepted` | Done |
| `contested` | Kept, and a review is open, for example because two devices used the same unit |
| `quarantined` | Kept as evidence, without any effect. `reason` says why |
| `conflict` | Another event already has this sequence or identifier. This one was not saved |
| `retry` | Not finished. The person who recorded it has to send it again |

All of them are final, except `retry`. Send an event again until a final answer arrives, and never change it.

An event is quarantined with these reasons, or with the reason of the command that refused it:

- `device_revoked`: a manager had stopped the device before the event arrived. An event that arrived earlier still counts.
- `other_person`: somebody else is signed in now.
- `no_cover`: the person did not have the same role here at that time.
- `clock_ahead`: the event is more than five minutes in the future.

A hold can be sent again to name another reader (`also_recorded_by`). It stays the same hold, and that person cannot release the loop either. A hold can only stop a loop. So it counts whoever is signed in and whatever the clock says, unless the device is revoked. The loop of a revoked device stops at once.

## The proof of a device

Each device makes a secret and keeps it. Enrolment registers its SHA-256 as `proof_hash`, and without it the answer is 422 `proof_required`. Every batch brings the secret as `proof`, and every request for a working copy brings it in the header `X-Device-Proof`. Without the right one the answer is 403 `device_not_proven`, nothing is saved, and no names are given. So a stopped device can neither send nor read under the name of another one.

A device that was enrolled before this has no proof yet. The first secret that it sends is registered for good, with a batch or with the first working copy after the upgrade. Without a secret it can neither send nor read. **Known gap:** until then, whoever is first decides. Open the page once on each tablet after the upgrade, signed in as somebody who gives care (an administrator gets no working copy, so that registers nothing), or stop the tablet and enrol it again.

## The working copy

It holds at most 1,000 entries of each kind, and `complete` says if that was enough. Lots without an expiry date and expired lots are left out. It names patients by the reference of the site, so a device must encrypt it. A revoked device gets `device_revoked` instead, and has to delete the copy that it has. The copy decides nothing: each use is judged when it arrives.

It also lists the stations, the meters with the limits of the current policy, and the booked sessions from yesterday until the day after tomorrow. A device never starts a booked session. It can only enter one [from paper](../sessions/downtime/README.md) after its end.

## Safe after a stop

Each event is saved first, then carried out under its `event_id`, and then its outcome is noted. If the server stops in between, the next identical request continues from there. If the effect was already saved, that is the outcome, whoever sends it again. Two tries at the same time cannot give an effect and a refusal.

## After an outage

The tablets of many centres then send at the same moment. The service lets two of them in at a time, and the others wait. On one laptop with 50 centres, two at a time emptied the queue soonest, and a reading entered at the ward took 22 instead of 14 milliseconds. With 40 at a time it took 600. A tablet can wait for minutes, and keeps everything until it has its answer.

## Quarantine

`total` counts the events in quarantine, and `waiting` those that were saved but not finished. `oldest_received_at` is the age of the oldest of both, for monitoring. The list has the oldest 200. There is no command yet that decides on a quarantined event.

## Jobs

`app/jobs` lets one worker at a time do a job. `take_job` gives a lease with a rising number. `finish_job` commits the effect and the end of the job together, and refuses a worker whose lease ended or was taken over (`LostLease`).

## Setup

Apply migrations 0020 and 0052, then give the runtime login:

- SELECT, INSERT and UPDATE `(revoked_at, revoked_event_id)` on `sync_device`
- SELECT, INSERT and UPDATE `(status, reason, settled_at)` on `sync_result`
- SELECT, INSERT and UPDATE `(fence, lease_until, attempt, finished_at)` on `job_lease`
- EXECUTE on `covered_at(timestamptz)` and `device_proven(uuid, text)`

`key_ref` says where the key of a device is kept. Never store the key itself. The downgrade is refused once a device or a job exists.
