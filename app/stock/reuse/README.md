# Reuse and discard of dialyzers

A dialyzer is used once. It may be used again only if the medical director approved that for its item, and if it passed the test after its last cleaning.

| Route | Purpose |
| --- | --- |
| `GET /api/v1/reuse-policies` | Every policy with its state, and the items that have labels |
| `POST /api/v1/reuse-policies` | Ask for reuse of an item, or of the patients' own dialyzers |
| `POST /api/v1/reuse-policies/{policy_id}/decision` | Approve or reject it, with a second factor |
| `POST /api/v1/reuse-policies/{policy_id}/end` | End reuse at once |
| `POST /api/v1/serials/{serial}/release-tests` | Record the test after a cleaning |
| `POST /api/v1/serials/{serial}/discard` | Discard a dialyzer |
| `GET /api/v1/sessions/{session_id}/dialyzer-check?serial=` | Whether a dialyzer fits the booked patient, before the start |

Every POST needs an `Idempotency-Key`. Retries work as described in the [session guide](../../sessions/README.md).

## Rules

- A manager asks and the medical director (`medical` role) decides. The two must be different people.
- A label takes the limit that is approved when the unit is labelled. Units labelled before the approval stay single use.
- After each use that leaves uses over, the unit is `UNTESTED` and cannot be used. The server decides whether a test passes. A failed test discards the unit.
- The policy in force also counts when the unit is used. A stricter or ended policy stops units that were released before it.
- A nurse, a technician or stores staff can discard a unit in any state. An unused one leaves the stock with a `discard` movement. Nothing brings a discarded unit back.
- The check before the start reserves nothing and stops nobody. The use is checked again when it is recorded.
- A reuse that happened anyway is kept as a contested claim, and the unit is held. See [conflicts](../conflicts/README.md).

| Code | Meaning |
| --- | --- |
| `reuse_not_approved` | No policy in force allows this use |
| `release_missing` | The unit was used and has no passed test since |
| `no_test_due` | The unit does not wait for a test |
| `already_discarded` | It was discarded before |

## Setup

Apply migration 0030. Units that were used before it are `UNTESTED` afterwards. Then give the runtime login:

- SELECT and INSERT on `reuse_policy`, `reuse_release` and `serial_discard`
- SELECT on `reuse_decision`
- EXECUTE on `decide_reuse(uuid, uuid, text, uuid, text)`

Publish the relationship model again before you sync `medical` assignments. The downgrade is refused once a policy or a discard was recorded. Repair forward, or restore a snapshot.

## Database rights of the service

```sql
GRANT SELECT, INSERT ON reuse_policy, reuse_release, serial_discard TO service;
GRANT SELECT ON reuse_decision TO service;
GRANT SELECT, INSERT, UPDATE (consumed_event) ON step_up_proof TO service;
GRANT EXECUTE ON FUNCTION public.decide_reuse(uuid, uuid, text, uuid, text) TO service;
```
