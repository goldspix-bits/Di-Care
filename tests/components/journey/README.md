# One synthetic shift

This proof installs into an empty database, works one shift over real HTTP and checks the rows that remain. `--suite integration` runs it. `--suite browser` starts from the same seed.

| File | Purpose |
| --- | --- |
| `seed.py` | People, station, stock, kit, labels and rates. No roster, session, use, count, invoice or metric |
| `verify_http.py` | The shift itself, with named logins |
| `totals.py` | Direct queries against totals worked out by hand. They never call the application |

## The shift

| Booking | What happens | Dialyzer | Invoice |
| --- | --- | --- | --- |
| SHIFT-1 | Start is refused on a held loop, then completed | SYN-DZ-1, scanned | Correct |
| SHIFT-2 | Shortened. SYN-DZ-1 is refused as another patient's. Saline is substituted | SYN-DZ-2, scanned | 100 rupees too high |
| SHIFT-3 | Completed, after checking the patient's own dialyzer | SYN-OWN-3, scanned | Billed as an operator dialyzer |
| SHIFT-4 | Cancelled after opening a dialyzer | SYN-DZ-3, wasted | Billed anyway |
| SHIFT-5 | Missed | None | None |
| SHIFT-6 | Completed | SYN-DZ-4, typed by hand | None yet |

The file is imported twice. Every later command that is accepted is sent twice, as after a lost reply, and once more with another time under the same key, which is refused. The sessions end while the service cannot reach the invoices, comparisons and figures, and while somebody turns the pages of the roster. The dialyzer count then finds two instead of six.

## In the browser

`--suite browser` serves the same seed and works the clinical part again with the real screens, from the import to all six outcomes. `tools/ci/browser-shift.mjs` holds the steps. Two answers are lost on the way, one for a start and one for a scan. A loop is held after the screen last looked. `verify_care` in `totals.py` then checks the rows, as it does after the HTTP shift.

A small helper beside the test server changes the loop and runs that check. It listens inside the disposable container only.

Then the billing person compares the day, losing one answer, and opens SHIFT-2. The invoices come in over HTTP, as from a billing system. After its corrected line arrives, the screen shows agreement and both revisions. `verify_correction` checks the rows and that stock did not move.

Last, the nurse opens the centre screen. A hold appears by itself, the network goes away and returns, a high reading with a lost answer holds the loop, and the shift is handed over with an owner for each gap.

The count, metrics and summary are not part of the browser shift, so only the HTTP shift covers them.
