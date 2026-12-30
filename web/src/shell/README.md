# Application shell

Build the web image from the repository root with `docker build -f web/Dockerfile -t di-care-web .`. The image serves the compiled shell on port 8765 and forwards `/api/` and `/callback` to `API_UPSTREAM`, which defaults to `http://api:8000`. Set it to a bare HTTP origin reachable from the container. The proxy rejects absolute request targets and other routes; deploy it behind the same-origin HTTPS endpoint used for identity. The browser must reach the configured application origin and identity provider.

The verified opaque subject is shown as Account ID. A name appears only if the person chose one for this tablet. The session expiry and allowed actions come from the authenticated identity service.

Views register with `registerShellViews`. Each `mountRoster(root, operations)` or `mountScan(root, operations)` adapter returns a disposal function. The shell disposes the active view when the session or context changes. A permitted roster adapter receives an authenticated CSV preview operation and a `csrf` getter for the generated client. The getter returns an empty string once the view is closed. `openScan` is present only for a person who may record a use. It closes the roster and opens the scan view for that session, and Back to roster returns to the same session. The older `commit`, `start`, `outcome`, `submit` and `receipt` operations reject as unavailable; views call the generated client instead.

`mountCentre`, `mountDigests`, `mountFollowUps`, `mountCounts` and `mountBilling` are optional. Each has its own button for the people who may read it. The Centre button appears for a person who may read water loops or handovers, and the Stock button for one who may read count differences. The Billing button appears for a person who may read billing reviews, and comparing a day again needs its own right.

`work.ts` holds the forms and commands that the work screens share. A command is saved only when the server says so. After a lost answer, only the identical request can follow. The roster and the scan view keep such a command in `unanswered.ts` for the same person at the same centre, also after another patient, another view or a lock, until the page closes. `step-up.ts` asks for the second factor in the provider's own window, for one action on one object.

An address that ends in `#report=<id>` opens that weekly report after the sign-in and the choice of a site. The address gives no access. Switching the user or signing out removes it, and locking keeps it.

All tabs of a browser share one session. When one tab signs in, changes the site or signs out, every other tab clears itself. Each question names the session that its page shows, and the server refuses one from an earlier session with `session_changed`.

The workspace locks after five minutes without a touch, a key or a scan. On a tablet that a manager set up, the care team can choose a 6-digit code. It opens their work again on that tablet only, for 12 hours after their full sign-in. Lock keeps the code, and Sign out removes it. See the [identity guide](../../../app/identity/README.md).

A typed time goes through `moment(entry)` of `work.ts`, not through `new Date`. When the clocks go back, an hour comes twice, and the field asks which one it was. When they go forward, one never comes, and the field says so. In both cases there is no moment until the time is clear. The choice is kept in the entry itself, so it never counts for another one. A date or time that is only half typed stops the save once, because the browser reports it as empty.
