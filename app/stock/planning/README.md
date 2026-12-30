# What a day needs

Compares the booked sessions of a day with the stock, and lists what is set aside. Both routes only read, and need `stock.read`. For synthetic installations only.

| Route | Purpose |
| --- | --- |
| `GET /api/v1/stock-plan?day=2026-12-25` | Sessions that have not started, the supplies for them, and what is short |
| `GET /api/v1/stock-aside` | Open reservations and holds, at most 200 of each |

## Rules

- Nobody chooses a kit before the session. So each kit is shown as if every session of the day used it. Do not add the kits up.
- `usable` counts lots that are not held and do not expire before that day. Stock reserved for a session of that day counts for it. Other reservations do not.
- If the stock of a lot is not known, `usable` and `short` are null. That is never shown as enough.
- Every session needs one dialyzer. Ready are units that may be used now. A used one counts only if it passed its test and its patient is booked that day. Labels that belong to patients are matched to the lots, so no lot gives more than it still has.
- The answer never names a patient.

**Known gaps:** deliveries on order are not known, so they are not counted. A dialyzer in its cleaning is not counted either, although it may be ready by then.
