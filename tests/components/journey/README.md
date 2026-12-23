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

The file is imported twice. Every accepted command is sent twice, as after a lost reply. The dialyzer count then finds two instead of six.

## Use it with a browser

The seed creates everything that the screens read, and `roster(day)` returns the file to import. After the browser has worked the clinical part of the shift, call `verify_care` in `totals.py`. `verify_office` also needs the count, invoices and metric run.

The browser suite does not drive the shift yet. It covers sign-in, context choice and logout.
