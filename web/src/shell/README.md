# Application shell

Build the web image from the repository root with `docker build -f web/Dockerfile -t di-care-web .`. The image serves the compiled shell on port 8765 and forwards `/api/` and `/callback` to `API_UPSTREAM`, which defaults to `http://api:8000`. Set it to a bare HTTP origin reachable from the container. The proxy rejects absolute request targets and other routes; deploy it behind the same-origin HTTPS endpoint used for identity. The browser must reach the configured application origin and identity provider.

The verified opaque subject is shown as Account ID; no display name is inferred. The session expiry and allowed actions come from the authenticated identity service.

Views register with `registerShellViews`. Each `mountRoster(root, operations)` or `mountScan(root, operations)` adapter returns a disposal function. The shell disposes the active view when the session or context changes. A permitted roster adapter receives an authenticated CSV preview operation; commit, start, and outcome reject as unavailable until their backend endpoints exist. Scan is not exposed until an authorized action and backend exist. Future views must bind to the adapter types; the shell must not infer success for unavailable operations.
