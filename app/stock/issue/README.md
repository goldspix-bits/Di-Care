# Serial use and stock ledger

This module records the dialyzer and kit actually used in a session and keeps an append-only ledger of stock movements. It serves synthetic installations only. The wire contract is in `contracts/openapi.json`, with its version under `x-contract-versions.stock`. Typed calls are in `web/src/generated/client.ts`.

## Routes

| Route | Action checked | Result |
| --- | --- | --- |
| `POST /api/v1/sessions/{session_id}/uses` | `session.record_use` | Records one accepted use with its kit |
| `GET /api/v1/sessions/{session_id}/use` | `session.read` | The recorded use, or 404 `use_not_recorded` |
| `GET /api/v1/serials/{serial}` | `stock.read` | A scanned unit, its version and its uses |
| `GET /api/v1/lots?code=` | `stock.read` | Lots with exactly this printed code |
| `GET /api/v1/kits` | `stock.read` | The latest revision of each kit recipe |

Retries, receipts and headers work as described in `app/sessions/README.md`. `If-Match` carries the session version. `serial_version` in the body carries the version last read for the serial.

## Recording a use

1. Read the serial and the kit.
2. Look up each scanned kit lot by its code. Two items may share a code, so the person may have to choose.
3. Send the use with one new UUID per component line. After a timeout, repeat the identical request with the same key.

A manual entry uses `capture: "manual"` with a `capture_reason`. It must still name a labelled serial, and it is never counted as a barcode scan. The server records what the client reports. It cannot tell a scanner from a keyboard.

A patient-owned dialyzer needs `byo_check`, in which staff confirm the serial, the model and the expiry by eye.

## Errors

| Status and code | Meaning |
| --- | --- |
| 409 `wrong_patient` | The dialyzer belongs to another patient. Stop and take another one |
| 409 `uses_exhausted`, `serial_unavailable`, `release_missing`, `reuse_not_approved` | The unit may not be used again. See [reuse](../reuse/README.md) |
| 409 `serial_in_use` | Another running session holds the unit |
| 409 `serial_changed`, `stale_version` | Read the serial or the session again |
| 409 `lot_expired`, `lot_expiry_unknown` | `fields` names the serial or the component line |
| 409 `use_already_recorded` | The session already has its dialyzer |
| 409 `session_not_started`, `session_not_delivered` | The session cannot have a use |
| 422 `byo_check_required`, `byo_check_not_applicable` | The check is for patient-owned units only |
| 422 `unknown_serial`, `unknown_lot`, `unknown_recipe` | Not known in this scope |
| 422 `substitution_required`, `invalid_substitution` | An item outside the recipe must name the planned item it replaced |
| 422 `serial_required` | The lot is labelled, so scan the unit |
| 422 `after_session_end`, `reversed_times`, `time_in_future` | Check `occurred_at` |

## Rules

- Each session has one accepted use, and each accepted use names one session, one patient and one serial.
- The first use of an operator unit takes one dialyzer from its lot. Repeats take none. Patient-owned units never do.
- The first accepted use binds an unassigned unit to its patient.
- A use may arrive after the session ended, if it happened at or before the end. An end earlier than a recorded use is refused in the same way, so the order of the two requests does not matter. It then adds a disposition revision.
- Kit quantities are what was used. They need not equal the recipe. A lot without a recorded expiry is allowed for a component and refused for a dialyzer.
- A recorded use is never refused because the lot balance is too low. The count shows the difference.
- Each movement of a labelled unit names it in `serial_id`. No other column says that a label was involved.
- A label needs a unit that is still there. Units that left a lot without a label, as waste or in a kit, reduce how many labels it can get. The database refuses more with `Serial labels exceed the stock on hand`. Labelling, waste and kit use take turns for each lot.
- Supplies opened for a cancelled or missed session leave stock as waste. A labelled unit is then discarded, and its movement names the serial as its source. If it was used before, it already left stock. A unit that belongs to another patient is refused.

## Database

Apply migration 0010. In addition to the grants for sessions, give the runtime login:

- SELECT and INSERT on `serial_use`, `actual_component` and `stock_movement`
- SELECT and UPDATE `(state, version)` on `serial_unit`
- SELECT on `stock_item`, `stock_lot`, `kit_recipe` and `recipe_component`
- From migration 0018, SELECT and INSERT on `serial_claim`, or every use fails. See `app/stock/conflicts/README.md`

The upgrade posts one receipt movement for every lot receipt, and one waste movement for every supply already recorded as opened. It stops if such a supply came from a lot with serial labels, because the record cannot say which unit was opened. Later receipts post themselves. The downgrade refuses to run once a use exists or a unit was discarded. Repair forward, or restore a snapshot.

## Replacing a dialyzer

A dialyzer that clots or leaks during a session is replaced with `POST /sessions/{id}/replacements`. It needs a scan of the new unit, a reason, and only the supplies that were opened in addition. Every unit passes the same checks as the first one, counts one use and leaves stock once. The session keeps all of them in order. `replaces` names the last dialyzer on record when somebody chose to replace it. If another one was recorded since, the answer is 409 `dialyzer_changed`, because the reason was given for the other one.

Billing compares the first dialyzer and shows a note that it was replaced. Weekly coverage counts the session only if every unit was scanned. The tablet records a replacement with a connection only.
