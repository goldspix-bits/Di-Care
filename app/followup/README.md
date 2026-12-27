# Incidents and follow-ups

Keeps an owner on every booking that did not go as planned, until the care team is done with it.

| Route | Purpose |
| --- | --- |
| `GET /api/v1/follow-ups` | Unresolved follow-ups, the earliest due first, and lost sessions that nobody follows |
| `POST /api/v1/incidents` | Join the affected sessions to one incident, each with an owner, a due time and an action |
| `GET /api/v1/sessions/{session_id}/bookings` | The original booking and each later one that replaced it, with the reasons. For everybody who can read the session |
| `GET /api/v1/incidents/{incident_id}` | One incident with every step of its follow-ups |
| `POST /api/v1/follow-ups/{follow_up_id}/plan` | Name the next step, or propose a new date |
| `POST /api/v1/follow-ups/{follow_up_id}/resolve` | End a follow-up (care team only) |

Every POST needs an `Idempotency-Key`. Plan and resolve also need the `previous_revision` that the person saw.

## States

| State | Meaning |
| --- | --- |
| `open` | Somebody owns the next step |
| `proposed` | A new date is suggested, with its session once that roster is imported. Still unresolved |
| `rebooked` | The care team confirmed the session that replaces the original |
| `done`, `not_needed` | The care team ended it for another reason |

`session` is always the original booking. A replacement never takes its place, and no step is edited or deleted.

- `unassigned` lists missed, shortened and cancelled sessions without a follow-up. One that was settled before the session was lost does not count.
- If a replacement is lost too, it appears there as a session of its own.
- A replacement must be another session of the same patient, on the same day or later, that is not missed or cancelled and replaces nothing else.

## Who may do what

`capture` and `manager` can open, plan and read. Only `capture`, the care team, can resolve. Handing over the shift does not end a follow-up. The database checks this as well.

## Refusals

| Code | Meaning |
| --- | --- |
| `already_followed` | This session has an unresolved follow-up |
| `nothing_to_follow` | The session was completed |
| `already_resolved` | The care team ended it |
| `stale_revision` | Somebody changed it, or the session was lost since the person looked. Read it again. Send the state that was shown as `session_state` |
| `wrong_replacement` | This session cannot replace the original, was itself moved to another one, or `rebooked` names none |
| `unknown_owner`, `due_in_past` | The owner does not work here, or the time has passed |

## Setup

Apply migration 0023, then give the runtime login:

- SELECT and INSERT on `incident`, `incident_booking` and `follow_up`
- EXECUTE on `holds_relation(text)`

The downgrade is refused once an incident exists.

**Known gaps:** resolving a follow-up does not close the handover task that its incident names. The care team closes that itself. The list shows 200 entries of each kind, and `more` says that there are others.
