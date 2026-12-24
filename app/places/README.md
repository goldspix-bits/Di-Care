# Places, names and look

An administrator names the own place, chooses how its header looks and asks for new places. A place is one site with one billing entity, or a site without one.

| Route | Purpose |
| --- | --- |
| `GET /api/v1/place` | The versions of name and look, and the new places that wait |
| `POST /api/v1/place/settings` | Save a new version |
| `POST /api/v1/place/settings/restore` | Use an earlier version again, as a new version |
| `POST /api/v1/place-requests` | Ask for a new site, a new billing entity or both |
| `POST /api/v1/place-requests/{id}/decision` | Approve or reject, with a second factor |
| `GET /api/v1/me/places` | The names of the places that the signed-in person may choose |

## Rules

- Every version stays, with who saved it and when. A change names the version it was made from, so nobody overwrites a change they have not seen.
- The header colour must carry white text with a contrast of 4.5 to 1. The logo is a PNG picture of at most 100 kB.
- A new place needs two administrators and a fresh second factor. Both become its first administrators, for 90 days, and then add its staff. See the [people guide](../people/README.md).
- A site or entity code is used once by an operator and never changes. The site code is also the `site_code` in the roster files.
- Whoever asked has to be an administrator still when the place is approved.

## Setup

1. Apply migration 0029. Its functions run as the owner of the tables.
2. Give the runtime login SELECT on `place_request`, `place_decision` and `place_setting`, and EXECUTE on `save_place_setting`, `request_place`, `decide_place` and `account_places`.
3. Without `account_places`, people choose their place by its IDs, as before.

## Limits

- A new place has no stations, water loop, items or rates yet.
- The page before the sign-in shows the project's own name, because nobody has chosen a place there.
- The screens are in English only.

## Database rights of the service

```sql
GRANT SELECT ON place_request, place_decision, place_setting TO service;
GRANT EXECUTE ON FUNCTION public.account_places(text, text),
    public.save_place_setting(uuid, integer, text, text, text, text, integer),
    public.request_place(uuid, text, text, text, text, text, text, text),
    public.decide_place(uuid, uuid, text, uuid, text) TO service;
```
