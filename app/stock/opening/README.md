# Opening counts

A centre starts with stock that no delivery explains. Its first count becomes the opening balance in three steps.

1. The warehouse counts the shelf by item, lot, unit and expiry, puts a label on each dialyzer, and saves the count.
2. The centre manager signs it with a second factor, or returns it with a reason. Nobody signs their own count, also not through a delegated shift.
3. The warehouse puts the signed count into stock. The server uses the saved lines, so nothing can change between the signature and the stock.

The stock then appears as a receipt from `Opening count`. The database refuses this source without a signature, and accepts each count once.

A lot that already has a history is refused, because its units would count twice. Correct such a lot with a normal count.

## Database rights of the service

The rights for deliveries, and:

```sql
GRANT SELECT, INSERT ON opening_count, opening_signature TO service;
GRANT SELECT, INSERT, UPDATE (consumed_event) ON step_up_proof TO service;
```
