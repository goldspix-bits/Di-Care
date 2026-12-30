# Usable stock

Says how much of each lot can be used, and lets staff reserve, hold and transfer stock. It reads the same ledger as [serial use](../issue/README.md).

| Route | Purpose |
| --- | --- |
| `GET /api/v1/availability?day=` | Every item with its lots. `day` plans ahead: lots that expire before it do not count |
| `POST /api/v1/reservations` | Set stock aside for a purpose, until a time |
| `POST /api/v1/reservations/{reservation_id}/cancel` | Free it again |
| `POST /api/v1/lots/{lot_id}/holds` | Stop the use of a whole lot, for example in a recall |
| `POST /api/v1/stock-holds/{hold_id}/lift` | Lift one hold |
| `POST /api/v1/transfers` | Send stock to another scope of the operator |
| `POST /api/v1/transfers/{transfer_id}/receive` | Receive it there |
| `GET /api/v1/transfers` | Goods on their way, and arrivals with some missing |

Every POST needs an `Idempotency-Key`. Retries work as described in the [session guide](../../sessions/README.md).

## Usable

Each lot has one status. The first that applies wins, so nothing is taken off twice.

1. `expired`: the expiry date has passed at the site. The lot is still usable on the date itself.
2. `held`: it has an open hold.
3. `unknown`: it has no recorded expiry, no receipt, a negative balance, or a last count that found another quantity.
4. `usable`: the ledger balance less what is reserved.

`usable` is null when the stock is not known. **Never show null as zero.** An item is unknown if one of its unexpired lots is, or if it has no lot. `known_usable` leaves the unknown lots out.

## Rules

- A reservation stops counting when it expires or is cancelled. If `source_ref` is a session, it also stops when the session has its recorded use, or was cancelled or missed.
- Two people cannot reserve the same unit. The database locks the lot and checks again.
- The newest count is the one that was counted last, whenever it arrived. If it found less than the records say, but too little for a review, the missing units are not usable.
- A unit whose label is held is on hand, but not usable.
- Reservations and holds do not stop a recorded use. The record shows what happened.
- Sent goods leave the sender's stock at once. They count at the other end only when received.
- The receiver names its own lot, with the same item code, unit, lot code and expiry. Each transfer is received once. If less arrives, `missing` shows the difference.
- The receiving scope can only use a lot that it already has. Set the item and lot up there first.
- A unit with a serial label cannot be transferred.

| Code | Meaning |
| --- | --- |
| `insufficient_stock` | Less is usable than was asked for |
| `stock_unknown`, `lot_held`, `lot_expired` | Nothing can be taken from this lot |
| `already_reserved` | This purpose already has a reservation on the lot |
| `labelled_stock` | The rest of the lot has serial labels |
| `wrong_lot`, `more_than_sent`, `already_received` | The receipt does not match the transfer |

## Setup

Apply migration 0017, then give the runtime login:

- SELECT on `lot_availability`
- SELECT, INSERT and UPDATE `(cancel_event_id)` on `stock_reservation`
- SELECT, INSERT and UPDATE `(lift_event_id)` on `stock_hold`
- SELECT and INSERT on `transfer_leg`

The view uses the rights of the login, so it also needs the grants for sessions, serial use and counts. The downgrade is refused once stock was reserved, held or moved. Repair forward, or restore a snapshot.
