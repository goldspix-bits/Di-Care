# Stock counts and variance cases

This module compares a physical count with the stock ledger and opens a case for each difference that needs review. It serves synthetic installations only. The wire contract is in `contracts/openapi.json`, with its version under `x-contract-versions.counts`. Typed calls are in `web/src/generated/client.ts`.

## Routes

| Route | Action checked | Result |
| --- | --- | --- |
| `POST /api/v1/counts` | `stock.count` | Records a count and opens its cases |
| `GET /api/v1/counts/{count_id}` | `variance.read` | The count, its lines and any late movements |
| `GET /api/v1/variance-cases` | `variance.read` | Open cases, the earliest due first |

Retries, receipts and headers work as described in `app/sessions/README.md`. A count needs no `If-Match`. `count_id` equals the `Idempotency-Key` that created it.

## Errors

| Status and code | Meaning |
| --- | --- |
| 422 `unknown_lot` | `fields` names the line. The lot is not in this scope or belongs to another item |
| 422 `currency_mismatch` | The unit cost is not in the site's currency |
| 422 `time_in_future` | Check `counted_at` |
| 422 `invalid_cursor` | Start again from the first page |
| 409 `command_conflict` | The key was used for something else |

## Rules

- `counted_at` is the cutoff. The count includes the movements that had happened by then and were recorded by the time it is saved. That set is stored and never changes.
- `delta` is observed minus expected. `expected` may be negative when a receipt was never entered.
- A movement that happened before the cutoff but was recorded later appears in `late_movements`. Count again to include it.
- `source_version` is a digest of the included movement identities. Equal digests mean that the same movements were compared.
- One line has at most one case, with every reason that applies:

| Reason | When |
| --- | --- |
| `quantity` | The difference is more than 5 base units |
| `value` | The estimated exposure is above zero and at or above the site's threshold |
| `repeat_cause` | An earlier case for the item within 28 site days has the same confirmed cause as the reported one |
| `unexplained_repeat` | An earlier case for the item within 28 site days, where either cause is unknown |
| `missing_cost` | No unit cost was given, so the exposure is unknown |
| `missing_threshold` | The site has no approved threshold |

- Exposure is the size of the difference times the unit cost. It ranks reviews and is not a realised loss or saving.
- The person who records the count owns its cases until they are reassigned. They are due after `review_days`.
- A difference that has none of these reasons opens no case. It is still on the count, but a later count does not treat it as an earlier case.
- A count never changes stock. Decisions, confirmed causes and corrections are not part of this module.

## Historical replay

`python -m tools.replay.stock stock.jsonl bookings.jsonl --value-threshold-inr 2000` writes one line per count with `count_id`, `signed_variance` and `triggers`. It uses the same rules on synthetic files and has no database, so old counts never change live stock.

| Trigger | Live reason |
| --- | --- |
| `quantity` | `quantity` |
| `value` | `value` |
| `repeat` | `repeat_cause`. The history gives the cause of every difference as known, so each earlier difference counts, also one that opened no case |

Each opening quantity must equal the count before it, every day with bookings needs a count, and the kits issued must equal the `kit_units` of the bookings. The bookings do not name the kit, so only one item of a site may have issues. Every difference needs a cause. A missing line, two versions of a line or any other unclear row stops the whole run.

## Database

`variance` in the settings is a list. Each entry names one centre with `operator_id`, `site_id` and `entity_id`, and what that centre approved: `value_threshold_minor`, `currency` and `review_days`. It never applies to another centre.

Since migration 0050, nothing can join a count after it was saved, and a newer count of a lot replaces the open case of an older one.

Apply migration 0011. In addition to the grants for the stock ledger, give the runtime login SELECT and INSERT on `count_snapshot`, `snapshot_movement`, `count_line`, `variance_case` and `variance_reason`.

The downgrade refuses to run once a count exists. Repair forward, or restore a snapshot.
