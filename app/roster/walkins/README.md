# Patients without a booking

A manager puts a patient who comes without a booking on the roster at once. When the booking arrives with a later file, it never becomes a second session unnoticed. For synthetic installations only.

| Route | Purpose |
| --- | --- |
| `GET /api/v1/walk-ins` | Walk-ins of the last seven days, bookings that wait, and what the last rosters used |
| `POST /api/v1/walk-ins` | Add a patient for today or yesterday, with the reason |
| `POST /api/v1/walk-ins/bookings/{booking_id}` | Decide on a booking that waits: `same` or `other` |

Only the `manager` role does this, and the database checks it again. Every POST needs an `Idempotency-Key`. Retries work as described in the [session guide](../../sessions/README.md).

## Rules

- A walk-in is a session like any other. Its number begins with `WALK-IN-`. The scan, the release of the water and the billing treat it like a booked one.
- Use the exact patient reference of the roster. Otherwise a later booking is not recognised.
- If the patient has an open session on that day, use that one. The walk-in is refused.
- A new booking of the same patient and day **waits**, and is not on the roster until a manager decides. Look at the list after each import.
- `same`: the booking is the walk-in. There is one session, and an invoice for the booking finds it.
- `other`: it is another treatment and gets its own session.
- A walk-in that was cancelled or missed makes no booking wait.
- A decision is final. Nothing is edited or deleted.

| Code | Meaning |
| --- | --- |
| `already_booked` | The patient has an open session on that day, or a booking that waits |
| `wrong_day` | Only today and yesterday are possible |
| `walk_in_not_delivered` | The walk-in was cancelled or missed, so the booking needs `other` |
| `already_decided` | Somebody decided before |

## Setup

Apply migration 0035. **Before the next roster is imported**, give the runtime login:

```sql
GRANT SELECT, INSERT ON walk_in, booking_match, match_decision TO service;
```

Without it, every import fails. The downgrade is refused once a walk-in exists. Repair forward, or restore a snapshot.

**Known gap:** without a manager on duty, nobody can add a walk-in. Give a covering colleague the role for that shift.
