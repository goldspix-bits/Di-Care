# Weekly metrics

This module counts how many delivered sessions had every dialyzer scanned, for one centre and week, and freezes each result with the sessions behind it. It serves synthetic installations only. The wire contract is in `contracts/openapi.json`, with its version under `x-contract-versions.metrics`. Typed calls are in `web/src/generated/client.ts`.

## Routes

All routes need the `manager` role.

| Route | Action checked | Result |
| --- | --- | --- |
| `POST /api/v1/metrics/runs` | `metrics.run` | Computes one week, starting on a Monday |
| `GET /api/v1/metrics/weeks/{week_start}` | `metrics.read` | The latest run, or 404 `not_computed` |
| `GET /api/v1/metrics/runs/{run_id}` | `metrics.read` | One exact run |
| `GET /api/v1/metrics/runs/{run_id}/sessions?metric=` | `metrics.read` | The sessions behind a value. `counted=true` keeps the numerator |

Retries, receipts and headers work as described in `app/sessions/README.md`.

## Definition, version 1

An eligible session was completed or shortened. It belongs to the week in which care started, on the site's calendar. Cancelled and missed bookings are not eligible. Every eligible session is in the denominator of all three metrics and in the numerator of exactly one.

| Metric | Numerator |
| --- | --- |
| `verified_coverage` | Every serial used was read by barcode |
| `unverified_capture` | A serial was recorded, but at least one was not read by barcode |
| `no_recorded_use` | No serial was recorded |

Change `DEFINITION_VERSION` whenever the same facts could give another result. Earlier runs keep their version.

## Unknown is not zero

| `unknown_reason` | Counts | Meaning |
| --- | --- | --- |
| `no_roster` | null | No booking or care is known for the week |
| `no_eligible_sessions` | 0 of 0 | Bookings exist, but nothing was delivered. There is no percentage |

`unresolved_sessions` counts running sessions and past bookings without an outcome. While it is above zero, the denominator may still grow. `week_complete` is false if the week was not over at the cutoff. `sources` shows when the roster, the sessions and the uses last recorded anything in this scope, so a silent source stays visible.

To combine centres, add the numerators and the denominators. Do not average percentages.

## Freezing

One statement reads all facts at `cutoff`. Later facts never change a run. Run the week again to include them. The database refuses a value that differs from its member sessions, and refuses new members afterwards.

## Historical replay

`python -m tools.replay.weekly < bookings.jsonl` writes one line for each site and week with `site`, `week_of`, `eligible` and `verified`. It uses the same rules on synthetic files. `capture` is one value, a list with one value per serial, or absent. Any unclear row stops the whole run.

## Database

A run keeps the time zone of the site with its sources. A later correction of the time zone changes no earlier run.

Apply migration 0013. In addition to the grants for sessions and serial use, give the runtime login SELECT and INSERT on `metric_run`, `metric_member` and `metric_value`. The downgrade refuses to run once a run exists. Repair forward, or restore a snapshot.
