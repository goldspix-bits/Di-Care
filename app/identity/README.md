# Optional identity service

This is a single-process, online service for synthetic installations. It serves a separate OpenAPI document at `/api/v1/identity/openapi.json`. Without configuration the identity routes are absent. Approval and clearance are unavailable. Session writes are described in `app/sessions/README.md`.

## Configuration

Use one Uvicorn worker behind HTTPS. Disable request URL logging on the application and proxy, including the callback query string. Keep the application and OIDC provider on separate origins. Set `DI_CARE_IDENTITY_CONFIG` to the path of a read-only server file. Register the origin plus `/callback` as the exact redirect URI for a public authorization-code client with PKCE S256. The discovery document must advertise authorization, token and JWKS endpoints below the configured issuer. The provider must issue RS256 ID tokens for this client alone.

```json
{
  "origin": "https://care.example",
  "issuer": "https://accounts.example/realms/demo",
  "client_id": "care",
  "bindings": [
    {
      "subject": "fictional-subject",
      "role": "capture",
      "scope": {
        "principal_id": "00000000-0000-4000-8000-000000000001",
        "assignment_id": "00000000-0000-4000-8000-000000000002",
        "operator_id": "00000000-0000-4000-8000-000000000003",
        "site_id": "00000000-0000-4000-8000-000000000004",
        "entity_id": null
      }
    }
  ]
}
```

Stock counts need the site's approved exposure threshold. Add an optional `variance` list with one entry for each centre: `operator_id`, `site_id`, `entity_id` (or null), `value_threshold_minor`, `currency` and, if seven days is wrong for the site, `review_days`. There is no default threshold. Without an entry, every counted difference of that centre opens a case marked `missing_threshold`.

Billing comparisons need an optional `billing` list. Each entry maps one `booked_service`, `payer` and actual `ownership` to the `setting`, `contract`, `package` and `service` of an approved rate, with `invoice_due_days`. A session without an entry goes to review as `missing_terms`.

Expenses need an optional `expenses` object with `limit_minor` and `currency`. Without it, nobody can enter one. See `app/finance/expenses/README.md`.

Give billing staff the `billing` role. It can import invoice observations, enter expenses and read amounts, and it has no chairside, roster or stock action. The `capture` role cannot read amounts from billing. The `manager` role can run and read weekly metrics, read variance cases and download the centre summary. It cannot record care, count stock or read billing.

Instead of `bindings`, set `"assignments": "database"`. Administrators then give and end access on a screen, without a restart, and the relation of each assignment is its role. See `app/people/README.md`. Administrators also name the places and add new ones. See `app/places/README.md`.

Give each group its own role. `capture` is for nurses and also ends clinical follow-up. `technician` runs sessions, scans, water and machines, and ends no clinical work. `stores` counts, moves and corrects stock, and sees no patient. `medical` approves the reuse of dialyzers.

Give an auditor the `auditor` role. It searches the audit and does nothing else. See `app/audit/README.md`.

Give the head office the `headoffice` role at each centre. It compares all of them, sees no patient, and changes nothing. See `app/network/README.md`. A manager types the monthly totals of the own centre, see `app/monthly/README.md`.

Give warehouse staff, or whoever receives goods at a site, the `warehouse` role. It can add items, enter deliveries and label units, and it has no chairside, count or approval action. Its assignment needs the relation `warehouse` and no delegation, because the database refuses other labels. Publish the relationship model again before you sync these assignments. See `app/stock/receiving/README.md`.

Set `IDENTITY_DATABASE_URL` to a dedicated `postgresql+psycopg` login with SELECT on public.site and public.principal and EXECUTE on public.scope_active(). Use a non-owner without superuser, role membership in the owner, or row-security bypass. Never reuse the migration account. The separately configured readiness probe does not supply this login.

Provision the principal's exact issuer and subject, site, optional entity and expiring assignment before enabling a binding. One subject can have one binding per operator, site and entity combination. A null entity selects site-only data. Grant `capture` only to an approved matching assignment. The trusted file supplies the role and the database checks current assignment validity. Without the relationship service described below, nothing else confirms the role. Revoke old assignments before changing roles, provision new assignments and bindings, then restart. Restarting discards all outstanding logins and sessions. Keep `local_demo` disabled outside the isolated test harness.

## Browser flow

1. Submit a same-origin form POST to `/api/v1/auth/login`. Repeating this action switches users, invalidates the previous application session and requests fresh login at the provider.
2. The callback returns a CSRF token. Keep it in memory. GET `/api/v1/me/contexts` lists active choices. POST the exact selected object to `/api/v1/me/context` as JSON with `X-CSRF-Token`. Replace the token with the returned value. The opaque HTTP-only session cookie rotates.
3. GET `/api/v1/sites/{site_id}?operator_id=…` with the selected site and operator. Include `entity_id` only for entity-specific access. The only fixed role is `capture`, which permits context selection, this site read, roster preview and commit, and session capture.
4. POST `/api/v1/auth/logout` with the current CSRF token. On logout or switch, cancel outstanding reads and discard in-memory results. The server requests cache and storage clearing, expires the application session and does not end unrelated provider sessions. A lost CSRF token requires fresh login.

Session lifetime is limited to 15 minutes or the ID token expiry, whichever comes first. No tokens are persisted in browser storage. A failed authorization lookup cannot fall back to a cached grant.


## Cover

Migration 0014 needs a row in `cover_grant` for every delegated assignment. The upgrade adds one for each existing delegation, with the same window. A new delegation gives no access until its cover is recorded. Cover lies within the assignment's own window and names the same person. Set `revoked_at` to end it. This works at once, cannot be undone, and leaves the original assignment alone.

## Relationship service

By default the server file and the database decide. An optional `relationships` object adds OpenFGA as a third check:

```json
{"relationships": {"url": "https://fga.example", "store": "01J…", "model": "01J…"}}
```

1. Use a store for Di-Care alone. `python -m app.identity.sync --create-store https://fga.example` creates one with the model in `app/identity/model.json` and prints the object for the settings. Set `OPENFGA_API_TOKEN` if the service requires a preshared key.
2. Run `python -m app.identity.sync` after every change of assignments, or keep it running with `--every 60`. Set `DATABASE_URL` to the login that provisions assignments, and `DI_CARE_IDENTITY_CONFIG` to the server file. The command makes the store match the assignments, removes everything else in it, reads it back and marks each assignment as synced. It locks no assignment while the service answers, so access can end at any time. What changed meanwhile is published in the next round.
3. Set each assignment's `relation` to its role: `capture`, `billing` or `manager`. The command reports assignments with any other relation. They stay unusable.
4. Grant the identity login EXECUTE on `public.policy_synced(text, text)`.

A role then counts only if the fixed role allows the action, the service confirms the person, role and scope with the pinned model, and the assignment is synced with that model. A relationship can take a role away and never adds an action. Changing the person, role or scope of an assignment blocks it until the next sync. If the service is down, slow or unclear, the answer is 503. No earlier answer is reused. The database still checks expiry, revocation and cover on every statement. Since migration 0052 it also checks there that the assignment still has the role, and the synced model, that the request was decided for.

## Second factor

A privileged command will need a proof that its person has just signed in with a second factor, for that action and that object. Set `"step_up": {"acr": "mfa"}` to the value your provider puts in the `acr` claim for such a login. The provider must also send `auth_time`. Do not let people enrol a second factor with their password alone. In Keycloak, keep the cookie step at the top of the login flow. Without it, one person cannot take over a shared browser from another. The demo realm in `tools/seed` shows a complete flow.

1. POST `{"action": "loop.release", "object_ref": "loop/1"}` to `/api/v1/auth/step-up` with the CSRF token. Open the returned `location` in a popup. The session and its cookie stay as they are.
2. The callback returns `proof_id` and `expires_at`. A login without the required `acr`, by another person or from before the request gives 403 `step_up_required`. Changing the context, switching or logging out cancels the request.
3. The command spends the proof in its own transaction, through `use_proof` in `app/identity/proof.py`. A proof works once, for five minutes, for one person, assignment, action and object. A command that rolls back leaves it unused.

Grant the identity login SELECT, INSERT and UPDATE (consumed_event) on `public.step_up_proof`. No role holds a privileged action yet, and no approval or clearance route exists, so this endpoint refuses everyone until those workflows arrive.

Downgrading from 0014 is refused once cover was ended or shortened, or a proof exists.

## Roster preview

Apply migration 0004 and grant the identity login SELECT on public.external_booking
and public.import_batch for preview. Preview needs read access only.

With a selected context, POST raw UTF-8 CSV to /api/v1/rosters/preview with
Content-Type text/csv and the current X-CSRF-Token. The preview uses the server's
register source for that context. An optional X-Roster-SHA256 header supplies
the expected hexadecimal SHA-256 digest of the raw bytes.

Use these columns in order:

    source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code

The site code must match the selected site and dates use YYYY-MM-DD. A preview
returns its computed checksum, expected row count, accepted rows, duplicate
line numbers, row errors and the last good import if present. A conflicting
booking ID needs correction. Each preview is read-only, including previews with
row errors.

## Short codes on shared tablets

A person who works at a tablet can choose a 6-digit code for it, so that a change of hands needs no full sign-in.

- It needs a tablet that a manager set up at that place and has not stopped, and the right to send entries from it.
- It works for 12 hours after the full sign-in, and using it does not extend that. Each session it opens still ends after 15 minutes at most.
- It opens the place where it was set. Access that has ended opens nothing, because every request checks it again.
- It is no second factor. Decisions that need one still go to the identity provider.
- Five wrong codes in a row remove it. So do a sign-out and a restart of the server.
- The server keeps only a salted hash, in memory, and never logs a code.

An account that is disabled only at the identity provider keeps its code until those 12 hours end. End its access here as well.
