# Shift readiness and handover

Shows whether a shift has what it needs, and makes sure that somebody owns everything that is missing.

| Route | Purpose |
| --- | --- |
| `GET /api/v1/shifts/{service_date}/{shift_code}/readiness` | The shift as it is now, with its open tasks |
| `POST /api/v1/shifts/{service_date}/{shift_code}/checks` | Save a check and hand over |
| `POST /api/v1/handover-tasks/{task_id}/close` | Close an action or a clinical follow-up |

Every POST needs an `Idempotency-Key`.

## Readiness

Stations, kits and staff each have a status: `ready`, `short` or `unknown`. **Unknown is not ready.** Show the shortages next to each other and never add them up. One missing station and two missing kits do not mean three patients.

| Part | How it is counted |
| --- | --- |
| Bookings | Sessions of the shift that are not finished, cancelled or missed. Null without an imported roster |
| Stations | Stations without an open fault |
| Kits | Whole kits that the usable stock allows on that day, for the newest revision of the kit in `recipe_id`. Stock reserved for a session of this shift counts |
| Staff | The numbers that a person entered in the last check. The product has no staff roster |
| Loops | The state now of each loop that serves a working station |
| Readings | Checks of the loop policy without a recent, usable reading |

Kits do not include dialyzers, because a dialyzer may be used more than once. A release that is valid now can end before the shift starts.

`gaps` lists what is missing: `roster_missing`, `stations_short`, `kits_short`, `kits_unknown`, `staff_short`, `staff_unknown`, `release_blocked`, `release_unknown` and `readings_missing`.

## Handover

A check is saved only if every gap has an owner and a due time. Send one task with `kind: "gap"` and the gap as its `reason`. An open task from an earlier check still counts.

- The server counts again when it saves. If a new gap appeared, the answer is `owner_required`, with the gaps in `fields`.
- `previous_revision` is the revision that the person saw. `stale_check` means that somebody else saved first.
- `recipe_superseded` means that the kit has a newer revision. The readiness names it in `newer_recipe_id`. Read the shift with that one, and save the check with it.
- A gap closes only when a later check no longer finds it. Nobody can close it by hand (`gap_open`).
- A new task with the same kind, reason and subject replaces the open one.
- `action` and `clinical` tasks stay open until somebody closes them, even when all gaps are gone.
- Only the care team closes a clinical task (`clinical_only`). A manager can give it another owner.
- An owner needs an assignment in the scope (`unknown_owner`).

`task_id` stays the same while a task is open, so other modules can link to it.

## Setup

Apply migration 0019, then give the runtime login:

- SELECT and INSERT on `shift_check`
- SELECT, INSERT and UPDATE `(closed_event_id, outcome)` on `handover_task`
- EXECUTE on `works_here(uuid)`

It also needs the grants for sessions, stock availability, readings and outages. The downgrade is refused once a check exists. Repair forward, or restore a snapshot.
