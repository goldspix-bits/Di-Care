# Monday digest

Freezes the last complete week with everything that still waits for somebody, and puts it into the inbox of each manager once. It sends nothing outside this service.

| Route | Purpose |
| --- | --- |
| `GET /api/v1/digests` | The caller's inbox, the newest first |
| `GET /api/v1/digests/{digest_id}` | One digest with its content |
| `GET /api/v1/digests/{digest_id}/pdf` | The same digest as a document |
| `POST /api/v1/digests/weeks/{week_start}/revisions` | Make a complete week again, with a reason |

All routes need the `manager` role. The POST needs an `Idempotency-Key` and the `previous_revision` that the person saw, or 0 if the week has no digest yet.

## What is in it

- The centre summary of that week. See `app/reporting/summary/README.md`.
- What waited when it was made, from any week: missing readings, machine loops on hold, handover tasks, follow-ups, lost sessions that nobody follows, and stock and expense decisions.
- When each source last recorded something. A source is stale if it recorded nothing in the 48 hours before the digest was made, or never. A digest with a stale source is labelled as stale, on the page and in the document.

The content is stored as text with its SHA-256, so a later fact changes neither the digest nor its document. A correction is a new revision with a reason. The old one stays, marked `superseded`.

## The Monday job

A worker calls `run_monday` in `service.py` under a manager's assignment, as often as it likes. It makes the digest of the last complete week on the site's calendar, unless that exists. The digest and its deliveries are saved together or not at all. If a worker stops, another one continues after `seconds`. No second digest or delivery can appear.

If no worker ran for a whole week, ask for that week with the POST route.

## Who gets it

Everybody with a present `manager` assignment at that place when the digest is made. A later manager gets the next digest or revision. Access is checked again on every read and download. When the role ends, the inbox and every document are closed to that person. The database delivers to nobody else.

## Refusals

| Code | Meaning |
| --- | --- |
| `not_found` | The person did not get this digest |
| `stale_revision` | There is another revision already. Read the inbox again |
| `week_not_over` | The week is still running |
| `invalid_week` | The date is not a Monday |

## Setup

Apply migration 0024, then give the runtime login:

- SELECT and INSERT on `digest_revision`, `digest_source` and `digest_delivery`
- EXECUTE on `digest_recipients()`

It also reads what the summary, handover, follow-up, stock decision and expense modules store. The downgrade is refused once a digest exists.

**Known gaps:** a digest covers one centre. Somebody who manages several gets one for each. The limit of 48 hours is fixed.
