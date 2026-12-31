# Expenses

Enters one bill, has somebody independent approve it, and sends it to a ledger exactly once. It serves synthetic installations only. It never pays anybody, submits a claim or changes stock.

| Route | Purpose |
| --- | --- |
| `POST /api/v1/expenses` | Enter one maintenance bill (billing) |
| `POST /api/v1/expenses/{expense_id}/reversals` | Ask to take back an accepted expense (billing) |
| `POST /api/v1/expenses/{expense_id}/decision` | Approve, return or reject a request (approver) |
| `GET /api/v1/expenses` | Open requests first, then the newest others, 200 at most |

Every POST needs an `Idempotency-Key`. Amounts are in the smallest unit, such as paise.

## From bill to ledger

1. Billing enters the bill, with its number in `source_ref`. The same bill cannot be entered twice.
2. An approver decides. `approve` makes one export line, in the same transaction. `return` and `reject` send nothing, and the bill can then be entered again as the next revision.
3. The export job sends every line without a final answer. All tries of a line have the same key, so a lost answer cannot make a second line.
4. A mistake is taken back by a reversal with its own decision. It sends the opposite amount and names the original line. This works only once the ledger has accepted the original. When the ledger accepts the reversal, the corrected bill can be entered.

| `export.status` | Meaning |
| --- | --- |
| `pending` | Not sent yet, or the answer was lost. It is sent again |
| `delayed` | The ledger has it, but has not decided. It is asked again |
| `accepted`, `rejected` | Final |
| `reversed` | Accepted, and later taken back |

## Who may decide

The role `approver`, with a fresh second factor for `finance.expense.decide` on `expense/{expense_id}`. It cannot be the person who asked, under any role, nor somebody who could act for that person at the time (`not_independent`).

## Refusals

| Code | Meaning |
| --- | --- |
| `policy_missing` | No limit is configured, so nobody can enter an expense |
| `over_limit`, `currency_mismatch` | Outside the configured limit |
| `duplicate_source` | This bill is open or already in the ledger |
| `already_requested` | A reversal of this expense is open |
| `already_decided` | Somebody else was faster |
| `not_accepted` | The ledger has not accepted the expense, so there is nothing to take back |
| `not_reversible` | The expense is not approved, is a reversal, or is already reversed |
| `not_now` | `decided_at` is more than five minutes from now |

## Setup

Apply migration 0022, then give the runtime login:

- SELECT and INSERT on `expense` and `export_ack`. Since migration 0051, only the billing role can add an answer, and only while the line is being sent
- SELECT on `expense_decision` and `export_line`
- EXECUTE on `decide_expense(uuid, uuid, text, uuid, text)`

Add `expenses` with `limit_minor` and `currency` to the identity configuration. Load the authorization model with the relation `approver`, and give it to people who do not enter bills.

A worker calls `export_pending` in `exporter.py` with an HTTP client for the ledger. No ledger address is configured in this repository. The ledger must keep one line for each `Idempotency-Key` and answer `POST /lines` with `status` and `receiver_ref`. A repeat also has the last `receiver_ref` in the header `Receiver-Ref`, and a reversal has that of the original in `Reverses-Ref`. `tests/doubles/receiver.py` shows the expected behaviour. Keep `seconds` longer than the timeout of the client.

### ERPNext

`erpnext.py` is an example of such a ledger. It turns each line into a draft of a Journal Entry in [ERPNext](https://docs.frappe.io/erpnext/user/manual/en/journal-entry), through its [REST API](https://docs.frappe.io/framework/user/en/api/rest). Give `export_pending` a client with `ErpNext(settings, "api_key:api_secret")` as its transport. `ErpNext` asks up to seven times for one line and waits up to 8 seconds each time, whatever the timeout of the client is. Keep `seconds` longer than that together. It has only been tested with a stand-in, never with a real ERPNext.

- An accountant submits or cancels the draft in ERPNext. Until then the line is `delayed`. Submitted means `accepted`, and cancelled means `rejected`. That is the end: if somebody cancels an entry after it was accepted, the line does not notice.
- ERPNext needs a custom field `di_care_key` on Journal Entry: type Data, unique, and not copied to other documents. The translator looks for the key there before it writes. It also needs a Property Setter for this field, with the property `set_only_once`, the type Check and the value 1. ERPNext then refuses every change of a key, whatever the role of the person is. The translator reads these settings before it writes an entry, and writes none if they are missing. If the entry that answered before is gone or has another key, for example because `settings` names another ERPNext, nothing is written or accepted. So do not delete a draft. Submit and cancel it to reject the bill, or restore a deleted one in ERPNext.
- The posting date of the draft is the day on which it is made, in the time zone of the company. The accountant corrects it before submitting, if the bill belongs to another month.
- `credit_account` cannot be an account of type Payable, because ERPNext then demands a supplier, and a line names none.
- Use an own user in ERPNext that can only read and create journal entries and read custom fields and property setters, and cannot submit anything.
- Only the currency of the company is sent. A bill in another currency, or of a category without an account, stays `pending`.
- If somebody changes the company, an account, a cost centre, an amount or a side of the draft, the line stays as it was, `pending` or `delayed`, because the draft is no longer the approved bill. It goes on once the draft is as before, or was cancelled after it was submitted. The posting date and the remarks can be changed, and a supplier can be named.
- The same holds if the accounts in `settings` change while a line waits for the accountant. The cost centre counts too. A line that is `pending` can also have a draft already, if the answer was lost. So change them only when no line is `delayed` or `pending`.
- A reversal waits until the original is submitted, and does not count if the original is cancelled meanwhile. Cancel the reversal then as well. It takes back exactly the accounts and suppliers of the original, whatever `settings` says by then. If the original has another key, company or currency by then, for example because `settings` names another ERPNext, nothing is written.

The downgrade is refused once an expense exists.

**Known gaps:** each expense can have one approved reversal. If the ledger rejects it, somebody has to settle that outside this service. The only category is `maintenance`.
