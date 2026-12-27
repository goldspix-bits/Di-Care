# Synthetic roster sessions

This module commits an accepted roster file, gives each booking one draft session, and records what actually happened. It serves synthetic installations only. The routes exist when the identity service is configured. The wire contract is in `contracts/openapi.json`, with its version under `x-contract-versions.sessions`. Typed calls are in `web/src/generated/client.ts`.

## Routes

| Route | Action checked | Result |
| --- | --- | --- |
| `POST /api/v1/rosters/commit` | `roster.commit` | Accepts the previewed CSV bytes and creates drafts |
| `GET /api/v1/rosters` | `roster.read` | One service date, counts by state and pages of sessions |
| `GET /api/v1/sessions/{session_id}` | `session.read` | One session |
| `POST /api/v1/sessions/{session_id}/start` | `session.start` | Starts a draft under a current release |
| `POST /api/v1/sessions/{session_id}/finish` | `session.terminate` | Records `completed` or `shortened` |
| `POST /api/v1/bookings/{booking_id}/outcome` | `session.close_undelivered` | Records `cancelled` or `missed`, with any opened supplies |
| `GET /api/v1/stations` | `station.read` | Stations with loop version and readiness, and the day it is at the centre |
| `GET /api/v1/receipts/{key}` | `events.read` | Whether your own command was saved |

Every write needs the same-origin session, `X-CSRF-Token` and `Idempotency-Key`. Session writes also need `If-Match` with the version last read. Commands additionally require the `events.submit` action.

## Retrying

Create one UUID for each intended change and send it as `Idempotency-Key`. After a timeout, repeat the identical request with the same key, including `occurred_at`. A new change returns 201. A repeat returns 200 with the original receipt and the session as it is now. Different content under a used key returns 409 `command_conflict`. `GET /receipts/{key}` returns 404 when nothing was saved for the signed-in person.

Committing the same file under a new key returns the original batch and creates nothing.

## Errors

| Status and code | Meaning |
| --- | --- |
| 409 `release_held`, `release_unknown` | The loop has no usable release. Do not retry automatically |
| 409 `release_stale` | The release or the loop version sent is out of date. Read the stations again |
| 409 `stale_version`, `session_ended`, `transition_not_allowed` | The session changed. Read it again |
| 409 `command_conflict` | The key was used for something else |
| 422 `roster_rejected` | `fields` lists lines and columns. Preview the file for details |
| 422 `reversed_times`, `time_in_future` | Check `occurred_at` |
| 422 `before_recorded_use` | The end is earlier than the recorded scan. Correct the time and send it again. The time of the scan itself is accepted |
| 422 `unknown_lot`, `unknown_serial`, `serial_required` | An opened supply does not match a lot or unit in this scope, or a labelled unit was not scanned |
| 409 `wrong_patient` | An opened unit belongs to another patient. Nothing was discarded |
| 409 `serial_unavailable` | An opened unit is in use, used up or already discarded |
| 404 `not_found` | Absent, or outside the selected scope |

## Rules

- The start guard locks the station and loop, checks the release before and after the write, and supplies the recorded start time from the database clock. Readiness from `GET /stations` is for display.
- Ending a session never consults the loop or billing data, and never needs a scan. A recorded scan only limits the end time. Missing facts leave the disposition in `review`, with `missing_scan` or `missing_rate`.
- Each delivered session gets a disposition at revision 1. A scan that arrives later adds a revision. Cancelled and missed sessions have none.
- Opened supplies are kept with the outcome event. They are waste and never a use. `app/stock/issue` posts them through `StockPort`. An opened unit from a labelled lot needs its `serial`, and may not belong to another patient.
- An occurrence time may be at most five minutes ahead of the database clock. An end equal to the start is valid.
- Reasons are lowercase codes and are required for every outcome except `completed`.
- `patient_id` is derived from the operator and the register's patient reference. `patient_ref` is the register's own label.

## When an end is refused because of a scan

`before_recorded_use` means that the entered end is earlier than the dialyzer scan already saved for the session. A dialyzer cannot be used after the session ended, so one of the two times is wrong. This is most likely a mistyped end, or two devices whose clocks differ.

- Nothing is saved, and the session stays `started`. Physical care is not affected, but the station still shows the session as running and the serial stays in use until the end is recorded.
- Show the scan time next to the entered end. It is `occurred_at` in `GET /sessions/{session_id}/use`. Staff correct the end and send it again with a new key.
- Any time from the scan onwards is accepted at once, so staff can always end the session. Never make them wait, and never change the time without asking them.
- If the scan has the wrong time, record the true end no earlier than the scan and report it. A saved scan cannot be corrected in this version.

## Database

Apply migration 0009. In addition to the grants described for identity, preview and command receipts, give the runtime login:

- SELECT and INSERT on `external_booking`, `care_session`, `session_event` and `service_disposition`
- UPDATE on `care_session (state, version, station_id, loop_version)`
- SELECT and INSERT on `import_batch`, `import_row` and `observation`
- SELECT and UPDATE `(operator_id)` on `centre_loop` and `centre_station`, which PostgreSQL requires for the guard's shared locks
- SELECT on `stock_lot` and `service_rate`
- From migration 0015, SELECT on `loop_hold` and `writer_contact`. Without it, no session can start. See `app/centre/writer/README.md`.
- From migration 0016, SELECT on `asset_fault`, for the same reason. See `app/centre/readings/README.md`.

The upgrade gives every existing booking a stable `booking_id`. It creates no sessions for them. Commit the file again to add the missing drafts. The downgrade refuses to run once any session exists. Repair forward, or restore a snapshot.
