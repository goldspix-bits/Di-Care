# Centre summary

This module puts one frozen metric run, the stock count differences open at its cutoff and the billing results at that time into one page, as data and as a PDF. It serves synthetic installations only. It writes nothing, schedules nothing and sends nothing. The wire contract is in `contracts/openapi.json`, with its version under `x-contract-versions.summaries`. Typed calls are in `web/src/generated/client.ts`.

## Routes

Both routes check `summary.read`, which only the `manager` role holds.

| Route | Result |
| --- | --- |
| `GET /api/v1/summaries/{run_id}` | The summary and its digest |
| `GET /api/v1/summaries/{run_id}/pdf` | The same summary as a document |

Compute a week first with `POST /api/v1/metrics/runs`, or read its latest run with `GET /api/v1/metrics/weeks/{week_start}`. Access is checked again on every download, so a link gives nothing to a person without a current grant. A run in another scope is 404 `not_found`.

## Contents

- Scan coverage from the run, with its cutoff, source times and unknown reasons. See `app/reporting/metrics/README.md`.
- Every difference open at the cutoff, with its reasons, owner and due date.
- `opened_in_week` counts the differences from counts made in that week, on the site's calendar. `past_due` compares the due time with the cutoff, not with today.
- `exposure` is an estimate for each currency. `without_cost` says how many differences it leaves out. Quantities are never added, because their units differ.
- `billing.week` counts the sessions of the week by billing state. A session belongs to the day on which care started, or to its booked day if it was never delivered.
- `billing.items` lists every session that still needed billing review at the cutoff, from any week, with the expected and invoiced amounts. A session that only waits for its invoice is counted, not listed.
- `billing.not_compared` counts the week's delivered sessions that billing has not compared since the care ended. Without any comparison, the document says so and shows no counts.
- No patient reference. Bookings are named by their source reference.

The `manager` role sees billing results here only. It cannot open the billing pages, import an invoice or start a comparison. The states and reasons are explained in `app/finance/comparison/README.md`.

An unknown figure is written out as unknown. It is never shown as zero or as a percentage.

## Same facts, same document

The run fixes the cutoff, so reading it later gives the same summary and the same bytes. The file holds no creation time. The digest printed in it is the SHA-256 of the summary, and matches `digest` in the data.

A late invoice therefore needs a new metric run to show up. An invoice becomes overdue by the date of the cutoff, not by today.

One exception: a count or comparison that was still being saved at the cutoff appears once it is saved. The digest then changes.

Letters outside Western European alphabets are written as codes such as `\u092a`, because the document uses only the fonts that every reader has.

## Database

This module needs no migration and no grant beyond those for metrics, stock counts, stock decisions and billing comparisons. A correction that is posted after the cutoff does not change the summary.
