# Readings, release and outages

Keeps readings of water loops, meters and machines, and lets an authorised person release a loop. The product contains no clinical limit. The site approves its own policy, and without one no loop can be released.

| Route | Purpose |
| --- | --- |
| `POST /api/v1/readings` | Record a value as it was shown, with its unit and time |
| `GET /api/v1/loops/{loop_id}` | State, open holds, the last reading for each check of the policy, and who runs on the loop |
| `POST /api/v1/loops/{loop_id}/release` | Release the loop |
| `POST /api/v1/assets/{asset_id}/outages` | Take an asset out of service, with an owner and a due time |
| `POST /api/v1/outages/{fault_id}/return` | Return it |
| `GET /api/v1/outages` | Open faults, the first one due first |

Every POST needs an `Idempotency-Key`. A release also needs `If-Match` with the loop version.

## Readings

A value is always kept as it was sent. `review` marks one that cannot be used:

- `wrong_unit`: another unit than the meter's. Nothing is converted.
- `counter_reset`: a counter shows less than before.
- `future`: more than two minutes ahead of the server.

A usable reading above the maximum of the current policy holds its loop at once (`held`). A reading for review holds nothing, but it stops new starts and a release until somebody reads again.

## Starts

A release alone is not enough for a start. If the site has a policy, the last reading received for each check of its newest revision must be usable, within the maximum and not older than `max_age_minutes`. Otherwise the start is refused with `release_stale`, and the loop shows as `stale`. The database checks this for every start. A new reading that is in order ends it without another release. A hold still needs a release.

Migration 0027 adds this. It needs no new grant. Before the upgrade, take a reading for every check, because starts stop where one is missing or old.

`running` lists the sessions on the loop, so that staff can go to these patients when it is held. It is null for a caller without `session.read`, such as the person who releases.

## Release

A person with the `release` role decides. That role records no readings or holds. The release is accepted only when all of this is true:

- The person has just signed in with a second factor for `loop.release` on `loop/<loop_id>`. See the [identity guide](../../identity/README.md).
- The loop version and the policy revision are still the ones that were read.
- There is exactly one reading for every check. It is the last one received of its kind, usable, within the maximum, recent enough and taken after the last hold was opened. The clock of a device can be wrong, so the reading also has to name that hold in `known_holds`: the `last_hold_id` of the loops that the device knew when the value was entered. The screens send it. A reading from a photo or an older screen names none, so it cannot release a loop that was ever stopped. Type the value in then.
- The person did not record these readings or report an open hold, also not through cover in either direction. Cover that ended up to a month before counts too, because the clock of a device can be wrong. A device that was offline for longer than that, with a clock that is wrong by as much, can still hide such a cover.
- The loop's designated writer, if any, is in contact and has nothing waiting.

The release closes every open hold and creates a new loop version. It ends after `release_minutes`. Then the loop is `stale` until the next release. Devices need a connection to release a loop.

| Code | Meaning |
| --- | --- |
| `evidence_incomplete` | A check has no acceptable reading. When the page shows the last hold, read the meters again and type the values in. |
| `not_independent` | Somebody else has to decide. |
| `stale_version`, `stale_policy` | Refresh, look at the readings again, and decide again. |
| `policy_missing` | The site has not approved a policy. |
| `step_up_required` | Sign in again with the second factor. |

## Outages

A fault with a `station_id` stops new sessions on that station (`station_out_of_service`). Running sessions can be ended. Its owner must have an assignment in the scope (`unknown_owner`). The owner returns the asset, or a person who may release loops. A return releases no loop, and a release returns no asset.

## Setup

Apply migration 0016, then give the runtime login:

- SELECT and INSERT on `asset_reading`
- SELECT, INSERT and UPDATE `(return_event_id)` on `asset_fault`
- SELECT on `asset_meter`, `loop_policy`, `loop_check`, `release_evidence` and `release_check`
- EXECUTE on `release_loop(uuid, uuid, bigint, integer, uuid[], uuid, text)` and `works_here(uuid)`

Grant SELECT on `asset_fault` together with the upgrade. Until then every start fails.

The database owner adds the site's approved configuration:

- `asset_meter`: each meter with its asset, loop, kind and unit
- `loop_policy` and `loop_check`: a revision for each loop, with a maximum and age for every kind. Add both in one transaction. To change a policy, add the next revision. Earlier ones cannot be edited. A release that was given under the earlier revision stays, but from then on every start is judged by the new one.
- An assignment with the relation `release` for each person who may decide

With OpenFGA, create a new store with `python -m app.identity.sync --create-store`, because the model has a new relation. Put its identifiers in the settings and synchronise.

The downgrade is refused once readings, faults or a policy exist. Repair forward, or restore a snapshot.
