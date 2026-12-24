# Treatments from paper

Without a connection, nobody can confirm that the water is released, so the application starts no treatment. If the care team treats a patient under its own downtime procedure, it writes that on a numbered sheet. Afterwards the sheet is entered here. For synthetic installations only.

| Route | Purpose |
| --- | --- |
| `POST /api/v1/downtime/{session_id}` | Enter the start and the end of one booked session from its sheet |
| `POST /api/v1/downtime/{session_id}/review` | A manager compares the entry with the sheet and the water log |
| `GET /api/v1/downtime` | Entries that are open or disputed, then those of the last 30 days |

Every POST needs an `Idempotency-Key`. Retries work as described in the [session guide](../README.md).

## Rules

- **This is never a way to start.** An entry holds the whole treatment, and it has ended. The database saves the start and the end together, or neither.
- The state of the water loop now says nothing about the past. So a held loop does not refuse the entry. The manager has to look at the water log on paper.
- Each sheet number is entered once, and each session has one sheet. The sheet may be up to seven days old.
- Send the used dialyzer afterwards as a [claim](../../stock/conflicts/README.md). Until then, the session waits for its scan.
- Whoever entered a sheet cannot compare it, also not while covering for somebody else.
- `disputed` stays on the list. Nothing is edited or deleted.

| Code | Meaning |
| --- | --- |
| `not_ended`, `too_long_ago` | The times do not fit an ended treatment of the last seven days |
| `already_begun` | The session was started, ended or entered before |
| `paper_entered` | This sheet number was used before |
| `not_independent`, `already_reviewed` | Somebody else has to compare it, or did |

## Setup

Apply migration 0036 and give the runtime login:

```sql
GRANT SELECT, INSERT ON downtime_entry, downtime_review TO service;
```

The downgrade is refused once a sheet was entered. Repair forward, or restore a snapshot.

**Known gap:** there is no command that corrects a disputed entry.
