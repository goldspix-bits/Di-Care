# Rates

One person asks for a rate, another price or an end, and a second person approves it with a second factor. For synthetic installations only.

| Route under `/api/v1/rates` | Who | Purpose |
| --- | --- | --- |
| `GET ` | Billing, approver | Rates, changes that wait, and services that have no rate today |
| `POST ` | Billing | Ask for a rate where none exists |
| `POST /{rate_id}/price` | Billing | Ask for another price from a day on |
| `POST /{rate_id}/end` | Billing | Ask to end a rate |
| `POST /{change_id}/decision` | Approver | Approve or reject. Needs a proof for `finance.rate.decide` on `rate/{change_id}` |

## Rules

- A request changes no price. An approval ends the old rate and starts the new one in the same step.
- A rate can end or change from today on, never earlier. Today is the date in the time zone of the centre. A past day keeps the price that was in effect.
- Two rates never cover the same day for the same payer, contract, package, service and care setting (`rate_overlap`).
- Nobody approves their own request, also not while they stand in for somebody (`not_independent`).
- `source_ref` names the contract page or letter. `inclusions` and `extras` are shown and are not compared with invoices.
- After an approval, compare the affected days again under Billing. A comparison is not repeated on its own.

## Setup

Apply migration 0038 and give the runtime login:

```sql
GRANT SELECT, INSERT ON rate_change TO service;
GRANT SELECT ON rate_decision, service_rate TO service;
GRANT EXECUTE ON FUNCTION decide_rate(uuid, uuid, text, uuid, text) TO service;
```

**Known gaps:** a contract that was agreed late cannot change the price of past days here. Which rate belongs to a booked service, payer and dialyzer is still part of the configuration (`billing`), without a second approver. The screen does not enter extras. Another price keeps the ones that the rate has.
