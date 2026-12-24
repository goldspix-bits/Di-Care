# Entries without a connection

A tablet keeps readings and dialyzer uses when the server does not answer, and sends them later. For synthetic data only.

| Without a connection                                        |                                                          |
| ----------------------------------------------------------- | -------------------------------------------------------- |
| A reading of a meter                                        | Saved on the tablet                                      |
| A dialyzer use in a session that has started                | Scanned against the list of the tablet, then saved there |
| Start or end of a session, release, approval, count, import | Not possible. Use paper                                  |
| Signing in, or opening the page again                       | Not possible. Use paper                                  |

## Rules

- The screen says "Saved on this tablet only" after the browser has confirmed the write. If the storage is full or fails, it says that nobody knows whether the entry was saved.
- A saved reading stops no water loop until the server has it. The screen tells the person to stop the loop if the value is above the limit.
- No session starts from this tablet while it has an unsent reading of the person who is signed in.
- Every entry keeps the key of its first request. So an entry whose answer was lost does not count twice.
- Entries are encrypted with a key that the page cannot export. Another person sees how many wait, and nothing else. Only the author sends them, after signing in again.
- Nothing is removed before a final answer. An entry that does not count stays visible until its author has dealt with it.
- Without an answer, the tablet waits longer after each attempt, for at most five minutes. It also tries when the connection returns, and on "Send now".

- The list for scanning has the running sessions, kits, lots and usable dialyzers. The tablet gets a new one every five minutes and deletes it after twelve hours. It is encrypted too, and shows the patient reference of the site. An unknown code is refused.
- A dialyzer that waits on this tablet cannot be used on it again. What other tablets did in the meantime is unknown, so the server decides about each use when it arrives.

## Setup

1. Serve the application over HTTPS. Browsers refuse the key store on other addresses, except on the same computer.
2. A manager signs in on each tablet, selects the site, and presses "Set this tablet up for offline entries".
3. Do not delete the website data of the browser, and do not use a private window. Both delete unsent entries for good.

Write the code of the tablet, shown at its bottom line, on its back. If it is lost, a manager stops it under "Tablets". That is final. The tablet deletes its list for scanning when it next has a connection. Entries that still wait on it will not count.

## Known gaps

- Whoever has the unlocked tablet and its browser profile can use the key. A stopped tablet without a connection keeps its list until the page is opened again after twelve hours.
- A session that started after the last list is not on it.
- A browser may delete website data when its disk is full. The tablet asks for protection from that, but the browser decides.
- Other tablets cannot see an unsent hold, reading or use.
- Tested with Chromium only. No real tablet, Safari or barcode scanner has been tried.
