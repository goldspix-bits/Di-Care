# Labels and returns

A damaged label is printed again, and goods go back to their supplier. For synthetic installations only.

| Route | Purpose |
| --- | --- |
| `GET /api/v1/labels/{serial}` | What is on the unit, where it came from, and every reprint |
| `POST /api/v1/labels/{serial}/reprints` | Record a new label for the same unit, with its reason |
| `POST /api/v1/supplier-returns` | Send one lot back, by quantity or by the label of each unit |
| `GET /api/v1/supplier-returns` | The latest 50 returns |

Only the `warehouse` role does this, and the database checks it again. Every POST needs an `Idempotency-Key`. Retries work as described in the [session guide](../../sessions/README.md).

## Rules

- A new label has the same serial. The screen shows it for printing only after its reason is saved. A used up, discarded or returned unit gets none.
- The label is a Code 128 barcode with its number in plain text. Print it without scaling.
- A return takes its goods out of stock at once. It cannot take more than is there, or what is reserved.
- A held or expired lot can go back, because that is often the reason.
- Labelled units go back by their label, and only if they were never used. Such a unit is `RETURNED` for good.
- One return note names each lot once. Nothing is edited or deleted.

| Code | Meaning |
| --- | --- |
| `label_ended` | The unit is used up, discarded or returned |
| `insufficient_stock` | More than is there, or some of it is reserved |
| `labelled_stock`, `label_on_other_lot`, `unknown_label` | The labels do not match the lot |
| `unit_not_returnable` | The unit was used, discarded, held or returned before |
| `already_returned` | This lot is on this return note already |

## Setup

Apply migration 0033 and give the runtime login:

```sql
GRANT SELECT, INSERT ON label_reprint, supplier_return, stock_movement TO service;
GRANT UPDATE (state, version) ON serial_unit TO service;
```

**Known gaps:** the credit note of the supplier is not tracked. The first label of a unit comes from the roll, and its number is scanned at the delivery.
