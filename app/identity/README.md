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

Stock counts need the site's approved exposure threshold. Add an optional `variance` object with `value_threshold_minor`, `currency` and, if seven days is wrong for the site, `review_days`. There is no default threshold. Without it, every counted difference opens a case marked `missing_threshold`. One process has one threshold, for all its bindings.

Billing comparisons need an optional `billing` list. Each entry maps one `booked_service`, `payer` and actual `ownership` to the `setting`, `contract`, `package` and `service` of an approved rate, with `invoice_due_days`. A session without an entry goes to review as `missing_terms`. Give billing staff the `billing` role. It can import invoice observations and read amounts, and it has no chairside, roster or stock action. The `capture` role cannot read amounts from billing. The `manager` role can run and read weekly metrics, read variance cases and download the centre summary. It cannot record care, count stock or read billing.

Set `IDENTITY_DATABASE_URL` to a dedicated `postgresql+psycopg` login with SELECT on public.site and public.principal and EXECUTE on public.scope_active(). Use a non-owner without superuser, role membership in the owner, or row-security bypass. Never reuse the migration account. The separately configured readiness probe does not supply this login.

Provision the principal's exact issuer and subject, site, optional entity and expiring assignment before enabling a binding. One subject can have one binding per operator, site and entity combination. A null entity selects site-only data. Grant `capture` only to an approved matching assignment. The trusted file supplies the role and the database checks current assignment validity. The role is not dynamically synchronized from a relationship service. Revoke old assignments before changing roles, provision new assignments and bindings, then restart. Restarting discards all outstanding logins and sessions. Keep `local_demo` disabled outside the isolated test harness.

## Browser flow

1. Submit a same-origin form POST to `/api/v1/auth/login`. Repeating this action switches users, invalidates the previous application session and requests fresh login at the provider.
2. The callback returns a CSRF token. Keep it in memory. GET `/api/v1/me/contexts` lists active choices. POST the exact selected object to `/api/v1/me/context` as JSON with `X-CSRF-Token`. Replace the token with the returned value. The opaque HTTP-only session cookie rotates.
3. GET `/api/v1/sites/{site_id}?operator_id=…` with the selected site and operator. Include `entity_id` only for entity-specific access. The only fixed role is `capture`, which permits context selection, this site read, roster preview and commit, and session capture.
4. POST `/api/v1/auth/logout` with the current CSRF token. On logout or switch, cancel outstanding reads and discard in-memory results. The server requests cache and storage clearing, expires the application session and does not end unrelated provider sessions. A lost CSRF token requires fresh login.

Session lifetime is limited to 15 minutes or the ID token expiry, whichever comes first. No tokens are persisted in browser storage. A failed authorization lookup cannot fall back to a cached grant.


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
