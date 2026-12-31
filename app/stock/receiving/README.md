# Receiving goods

Enters what a supplier delivers, by item and lot, and puts a label on each unit that is scanned one by one. It feeds the same ledger as [serial use](../issue/README.md). For synthetic installations only.

| Route | Purpose |
| --- | --- |
| `GET /api/v1/stock-items` | Every item with the units it can be received in |
| `POST /api/v1/stock-items` | Add an item with its single unit and its packs |
| `POST /api/v1/goods-receipts` | Enter one delivery note with all its lines |
| `GET /api/v1/goods-receipts` | The latest 50 deliveries |

Only the `warehouse` role adds items and receives. Everybody with `stock.read` can read the items. Every POST needs an `Idempotency-Key`. Retries work as described in the [session guide](../../sessions/README.md).

## Rules

- A delivery is saved with every line, lot, label and stock movement, or not at all.
- A quantity is converted to the item's single unit. One that has no exact result is refused.
- A second delivery of a known lot adds to it. It must have the same expiry date.
- `expiry: null` says that the package shows none. Such a lot is `unknown` and never usable.
- With `serials`, the number of labels equals the number of single units. A label is unique for the whole operator.
- Each labelled unit is for **one use**, unless a [reuse policy](../reuse/README.md) was approved for its item.
- Nothing is edited or deleted. Correct a wrong quantity with a count and its adjustment.

| Code | Meaning |
| --- | --- |
| `already_received` | This supplier's delivery note was entered before |
| `item_exists` | An item with this code exists |
| `unknown_unit` | The item or its unit is not known here |
| `quantity_not_exact` | The quantity has no exact result in single units |
| `lot_expiry_differs` | The lot is known with another expiry date |
| `label_count_differs`, `label_in_use` | The labels do not match the units, or one is on another unit |

`fields` names the line, counted from 0.

## Setup

No migration is needed. Give the runtime login SELECT and INSERT on `stock_item`, `unit_conversion`, `goods_receipt`, `receipt_line`, `stock_lot`, `lot_receipt` and `serial_unit`. For the role itself, see the [identity guide](../../identity/README.md).

**Known gaps:** a pack size cannot be changed later. Labels are not printed here. A patient's own dialyzer is not registered here. The database itself checks the warehouse assignment for labels only; for the other rows, the application does.
