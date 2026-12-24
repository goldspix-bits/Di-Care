# Entries without a connection

A tablet keeps readings and dialyzer uses when the server does not answer, and sends them later. For synthetic data only.

| Without a connection                                         |                         |
| ------------------------------------------------------------ | ----------------------- |
| A reading of a meter                                         | Saved on the tablet     |
| A dialyzer use, if its serial and lots were looked up before | Saved on the tablet     |
| Start or end of a session, release, approval, count, import  | Not possible. Use paper |
| Signing in, or opening the page again                        | Not possible. Use paper |

## Rules

- The screen says "Saved on this tablet only" after the browser has confirmed the write. If the storage is full or fails, it says that nobody knows whether the entry was saved.
- A saved reading stops no water loop until the server has it. The screen tells the person to stop the loop if the value is above the limit.
- No session starts from this tablet while it has an unsent reading of the person who is signed in.
- Every entry keeps the key of its first request. So an entry whose answer was lost does not count twice.
- Entries are encrypted with a key that the page cannot export. Another person sees how many wait, and nothing else. Only the author sends them, after signing in again.
- Nothing is removed before a final answer. An entry that does not count stays visible until its author has dealt with it.
- Without an answer, the tablet waits longer after each attempt, for at most five minutes. It also tries when the connection returns, and on "Send now".

## Setup

1. Serve the application over HTTPS. Browsers refuse the key store on other addresses, except on the same computer.
2. A manager signs in on each tablet, selects the site, and presses "Set this tablet up for offline entries".
3. Do not delete the website data of the browser, and do not use a private window. Both delete unsent entries for good.

To stop a lost tablet, a manager calls `POST /api/v1/devices/{device_id}/revoke`. There is no screen for this yet.

## Known gaps

- Whoever has the unlocked tablet and its browser profile can use the key.
- A browser may delete website data when its disk is full. The tablet asks for protection from that, but the browser decides.
- Other tablets cannot see an unsent hold, reading or use.
- Tested with Chromium only. No real tablet, Safari or barcode scanner has been tried.
