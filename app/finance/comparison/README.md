# Billing comparison

This module stores what a billing system shows and compares it with delivered sessions. It serves synthetic installations only. It never issues an invoice, submits a claim, moves money or changes stock. The wire contract is in `contracts/openapi.json`, with its version under `x-contract-versions.billing`. Typed calls are in `web/src/generated/client.ts`.

## Routes

All routes need the `billing` role and a context with a billing entity.

| Route | Action checked | Result |
| --- | --- | --- |
| `POST /api/v1/billing/invoices` | `finance.invoice.import` | Stores invoice line revisions and compares their sessions |
| `POST /api/v1/billing/comparisons` | `finance.compare` | Compares every delivered session booked for one day |
| `GET /api/v1/billing/reviews` | `finance.review.read` | Current reviews, without matched ones unless asked for |
| `GET /api/v1/billing/reviews/{session_id}` | `finance.review.read` | One review with its invoice revisions and history |

Retries, receipts and headers work as described in `app/sessions/README.md`. Reviews contain no patient reference.

## Comparing

The delivered session is the reference. Its scan gives the ownership, its start gives the date, and the `billing` settings give the service code, price key and due days. The price comes from the one approved rate that covers the date.

| State | Meaning |
| --- | --- |
| `pending` | No invoice yet, through the due date |
| `overdue` | No invoice, from the day after the due date. This is worked out when you read |
| `matched` | Everything agrees |
| `mismatch` | At least one fact differs. Unknown facts are listed as well |
| `unavailable` | Nothing is known to differ, but a needed fact is unknown |

| Reason | Meaning |
| --- | --- |
| `invoice_ownership`, `invoice_code`, `invoice_date`, `invoice_amount`, `invoice_currency` | The invoice differs. Amounts in different currencies are not compared |
| `not_delivered` | A cancelled or missed session has an invoice |
| `not_finished` | The session has not ended |
| `multiple_invoices` | Two source lines name one session. Neither is chosen. It can stand beside `not_delivered` or `not_finished` |
| `missing_scan` | No accepted dialyzer scan |
| `missing_terms`, `missing_rate` | No mapping, or no exact approved rate for this kind of service |
| `missing_amount`, `missing_currency`, `missing_invoice_ownership` | The source does not say |

A booking for another date is listed in `notes` as `booking_date`. It never causes a review by itself.

## Corrections

Send the corrected line with the same `source` and `line_ref` and a higher `revision`. The session is compared again at once. Every invoice revision and comparison is kept. A new comparison is written only when something changed. An older revision that arrives late is stored and not compared.

## Errors

| Status and code | Meaning |
| --- | --- |
| 422 `unknown_booking` | `fields` names the line. No session exists for that booking in this scope |
| 409 `revision_conflict` | This line revision is already stored with other content |
| 409 `invoice_moved` | The line already belongs to another session |
| 422 `entity_required` | Choose a context with a billing entity |
| 422 `time_in_future`, `invalid_cursor` | Check the request |
| 409 `command_conflict` | The key was used for something else |

## Database

Apply migration 0012. In addition to the grants for sessions, give the runtime login SELECT and INSERT on `invoice_fact` and `comparison_case`, and SELECT on `service_rate`. A comparison that finds an exact price also adds a disposition revision to the session.

The downgrade refuses to run once an invoice or comparison exists. Repair forward, or restore a snapshot.

## Historical replay

`python -m tools.replay.billing bookings.jsonl rates.jsonl` writes one line per delivered booking with `booking_id`, `service`, `decision` and `illustrative_rate_inr`. It uses the same comparison rules on synthetic files and touches no database. Decisions are `aligned`, `review`, `overdue` and `pending`. The history has no invoice amounts, so amounts are not compared there. A missing or ambiguous rate gives `review` and a null rate. Any unclear row stops the whole run.
