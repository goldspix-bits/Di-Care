# Stock decisions

Corrects a counted difference, but only when somebody independent agrees.

| Route | Purpose |
| --- | --- |
| `POST /api/v1/variance-cases/{case_id}/adjustments` | Ask to post the difference of a case |
| `POST /api/v1/stock-adjustments/{adjustment_id}/reversals` | Ask to take back a posted adjustment |
| `POST /api/v1/stock-adjustments/{adjustment_id}/decision` | Approve, return or reject a request (checker) |
| `GET /api/v1/stock-adjustments` | Open requests, or with `case_id` the whole history of a case |
| `GET /api/v1/stock-adjustments/reversible` | The newest 200 corrections that can still be taken back |

Every POST needs an `Idempotency-Key`.

## From count to correction

1. A count finds 128 where the records say 140. Its case is open, and the lot is `unknown`.
2. Somebody asks for the correction, with a cause and a reference to the evidence. The server takes the quantity, -12, from the case.
3. A checker decides. `approve` adds one movement of -12, closes the case with its cause, and the lot is usable again. `return` and `reject` move nothing, and the case stays open. A returned request is asked again as the next revision.
4. A mistake is reversed by a second request with its own decision. It adds the opposite movement and opens the case again. Nothing is ever edited or deleted.
5. A device may report an old use only after the correction. The same difference is then taken off twice, so the lot is `unknown` until somebody counts it again.

## Who may decide

The role `checker`, with a fresh second factor for `stock.adjustment.decide` on `adjustment/{adjustment_id}`. The checker cannot be the person who asked or the person who counted (`not_independent`). That also holds under another role, and if either could act for the other at that time or can do so now.

## Refusals

| Code | Meaning |
| --- | --- |
| `already_requested` | A request for this case is open, or the case is already corrected |
| `already_decided` | Somebody else was faster |
| `superseded` | A newer count or correction of the lot exists. Use that one |
| `late_movement` | A movement from before the count arrived after it, and may explain the difference. Count again |
| `labelled_units_missing` | More is missing than the lot has without a label. Discard the missing units by their label |
| `not_reversible` | The adjustment is not posted, is a reversal, or is already reversed |
| `not_now` | `decided_at` is more than five minutes from now. A correction cannot be dated back |

## Setup

Apply migration 0021, then give the runtime login:

- SELECT and INSERT on `adjustment`
- SELECT on `adjustment_decision` and `movement_link`
- EXECUTE on `decide_adjustment(uuid, uuid, text, uuid, text)`

Reading the stock now also needs SELECT on `count_snapshot`, `snapshot_movement` and `observation`. The service cannot change a request, a case or a decision itself. Load the authorization model with the relation `checker`, and give it to people who neither count nor ask. The downgrade is refused once a request exists.

Since migration 0050, a correction cannot take labelled units off a lot, because a number does not say which label is gone. Discard the missing unit by its label, which takes it off the stock, and count the lot again.
