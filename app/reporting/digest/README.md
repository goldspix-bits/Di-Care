# Monday digest

Freezes the last complete week with everything that still waits for somebody, and puts it into the inbox of each manager once. It sends nothing outside this service.

| Route | Purpose |
| --- | --- |
| `GET /api/v1/digests` | The caller's inbox, the newest first |
| `GET /api/v1/digests/{digest_id}` | One digest with its content |
| `GET /api/v1/digests/{digest_id}/pdf` | The same digest as a document |
| `GET /api/v1/digests/weeks/{week_start}/rollup` | One week over every centre that the caller manages |
| `POST /api/v1/digests/weeks/{week_start}/revisions` | Make a complete week again, with a reason |

All routes need the `manager` role. The POST needs an `Idempotency-Key` and the `previous_revision` that the person saw, or 0 if the week has no digest yet.

## What is in it

- The centre summary of that week. See `app/reporting/summary/README.md`.
- What waited when it was made, from any week: missing readings, machine loops on hold, handover tasks, follow-ups, lost sessions that nobody follows, and stock and expense decisions.
- When each source last recorded something. A source is stale if it recorded nothing in the 48 hours before the digest was made, or never. A digest with a stale source is labelled as stale, on the page and in the document.

The content is stored as text with its SHA-256, so a later fact changes neither the digest nor its document. A correction is a new revision with a reason. The old one stays, marked `superseded`. The database shows a digest only to a manager who got it or made it.

## The Monday job

A worker calls `run_monday` in `service.py` under a manager's assignment, as often as it likes. It makes the digest of the last complete week on the site's calendar, unless that exists. The digest and its deliveries are saved together or not at all. If a worker stops, another one continues after `seconds`. No second digest or delivery can appear.

If no worker ran for a whole week, ask for that week with the POST route.

## Who gets it

Everybody with a present `manager` assignment at that place when the digest is made. A later manager gets the next digest or revision. Access is checked again on every read and download. When the role ends, the inbox and every document are closed to that person. The database delivers to nobody else.

## Several centres

The rollup adds the latest digests that the caller got, from every centre of the same operator where the caller is a manager now. It stores nothing.

- A pooled rate adds the numerators and the denominators. It is never a mean of rates.
- A centre without a digest is listed with empty figures. So is one whose digest was corrected after the caller's last one, with `superseded`. `left_out` counts it, and `complete` is false. A figure that no centre has is null, not zero.
- Figures with another metric definition are not added.
- Amounts of money and stock quantities are not pooled, because currencies and units differ.
- `freshness` is stale if one centre's digest is.
- When the role at a centre ends, the centre disappears. If the access service does not answer, the request fails instead of leaving a centre out.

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
- EXECUTE on `digest_recipients()` and, since migration 0051, `digest_superseded(date, integer)`

It also reads what the summary, handover, follow-up, stock decision and expense modules store. The downgrade is refused once a digest exists.

**Known gaps:** the rollup has no document of its own. The limit of 48 hours is fixed.
