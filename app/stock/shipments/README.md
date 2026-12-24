# Shipments between places

Goods go from one place of an operator to another, with or without labels. For synthetic installations only.

| Route | Purpose |
| --- | --- |
| `GET /api/v1/shipments` | Everything on its way from or to this place, and the places that can receive |
| `POST /api/v1/shipments` | Send one lot, by quantity or by the label of each unit |
| `POST /api/v1/shipments/{transfer_id}/arrival` | Record what really arrived |
| `POST /api/v1/shipments/{transfer_id}/settlement` | The sender says what became of the rest |

The roles `capture`, `stores` and `warehouse` may do this. Every POST needs an `Idempotency-Key`. Retries work as described in the [session guide](../../sessions/README.md). The older routes under `/transfers` still work for goods without labels.

## Rules

- Sent goods leave the stock of the sender at once. They are in the stock of nobody until they arrive.
- Labelled units go by their label, and only if they were never used. The label stays the same. The old row of the unit is `SENT` for good, and the unit gets a new row where it arrives.
- The first arrival adds the item and the lot to the receiving place. It is refused if the item has another base unit there, or the lot another expiry date.
- A shipment is received once. If less arrives, the rest stays open until the sender settles it.
- `back` returns goods to the stock of the sender. `lost` gives them up. Both need a reason. Together with the arrival, they never exceed what was sent.
- Nothing is edited or deleted.

| Code | Meaning |
| --- | --- |
| `labelled_stock` | These units have labels, so name each one |
| `unit_not_sendable` | The unit was used, is held, or is not in this lot |
| `label_not_on_way` | The label is not in this shipment, or arrived or was settled before |
| `more_than_sent` | More than what is still open |
| `already_received` | Somebody recorded the arrival before |
| `item_differs`, `lot_expiry_differs` | The receiving place knows these goods differently |
| `same_place`, `unknown_destination` | Choose another place |

## Setup

Apply migration 0034 and give the runtime login:

```sql
GRANT SELECT, INSERT ON transfer_leg, stock_movement, stock_item, unit_conversion, stock_lot, serial_unit TO service;
GRANT UPDATE (state, version) ON serial_unit TO service;
GRANT EXECUTE ON FUNCTION transfer_places() TO service;
```

`transfer_places()` shows the names of all places of the operator to everybody who works for it, and nothing else of them.

The downgrade is refused once labelled units were sent or a shipment was settled. Repair forward, or restore a snapshot.
