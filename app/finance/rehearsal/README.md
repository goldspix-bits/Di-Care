# Exercises with made-up money

Two sums that finance can try before anybody agrees on a contract. They store nothing, so they cannot post a payment.

- `POST /api/v1/exercises/share`: the share of a partner, counted by what was billed and by what was collected. For ₹3,000 billed, ₹2,700 collected and 20% these are ₹600 and ₹540. The other ₹300 stays unresolved until somebody explains it. Overlapping rates are refused, an amended charge replaces the earlier one, and a repeated import counts once.
- `POST /api/v1/exercises/package`: what is left of a prepaid package, with part payments, a refund and the last day.
