# Entries without a connection

A tablet keeps readings and dialyzer uses when the server does not answer, and sends them later. For synthetic data only.

| Without a connection                                     |                                                                                                  |
| -------------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| Opening the page again, on a tablet that was set up      | Works. The page itself is kept on the tablet                                                     |
| Unlocking with a short code                              | Works for people who set their code on this tablet in the last 72 hours                          |
| A reading of a meter                                     | Saved on the tablet, with a warning above the limit                                              |
| A dialyzer use in a session that has started             | Scanned against the list of the tablet, then saved there                                         |
| The end of a running session                             | Saved on the tablet                                                                              |
| A finished treatment from a numbered paper sheet         | Saved on the tablet, and [compared by a manager](../../../app/sessions/downtime/README.md) later |
| **Start of a session**, release, approval, count, import | Not possible. Use paper                                                                          |
| The first sign-in with name and password                 | Not possible                                                                                     |

## Rules

- The screen says that an entry was saved on this tablet after the browser has confirmed the write. If only the answer was lost, the server can have the entry too, so the screen never says that it does not. If the storage is full or fails, it says that nobody knows whether the entry was saved.
- A saved reading stops no water loop until the server has it. The screen tells the person to stop the loop if the value is above the limit.
- No session starts from this tablet while it has an unsent reading, whoever took it, and no loop is released from it. This also holds for a person who saves nothing on the tablet, and while its store cannot be opened. They see that a reading waits, and nothing else about it. Every page of the same browser looks into the store again before it sends a start or a release.
- A reading that reached the server and does not count stops both as well, until its author has read the meter again and closed it on the tablet.
- An entry that cannot be read any more counts as a reading, because nobody can say what it was. Read all meters again and enter the paper notes. Then a manager removes it on the tablet. Until then the tablet saves no dialyzer use and ends no treatment. The same holds if what it learned since the last list cannot be read.
- Every entry keeps the key of its first request. So an entry whose answer was lost does not count twice.
- Entries are encrypted with a key that the page cannot export. Another person sees how many wait, and nothing else. Only the author sends them, after signing in again.
- Nothing is removed before a final answer. An entry that does not count stays visible until its author has dealt with it.
- Without an answer, the tablet waits longer after each attempt, for at most five minutes. It also tries when the connection returns, and on "Send now".

- Entries leave in the order in which they were saved, so a paper sheet arrives before its dialyzer.
- After 24 hours without contact, the tablet says to call the regional duty lead. After 60 hours, or with less than 50 MB of storage, it says to use paper. It never deletes an unsent entry.
- While somebody works without a connection, the page makes no call to the server at all. Once the server answers again, the person unlocks once more, and the tablet sends.
- Five wrong codes remove the person from the tablet. So does signing out, or a manager who stops the tablet.
- The list for scanning has the running and booked sessions, kits, lots, meters and usable dialyzers. The tablet gets a new one every five minutes and deletes it after 72 hours. It is encrypted too, and shows the patient reference of the site. An unknown code is refused. If the server says that the tablet was stopped, with any answer, the list goes at once, nobody can unlock the tablet with a code any more, and it saves nothing new. Dialyzer uses and readings that wait are still sent, so that a manager sees them, but they do not count.
- A reading that neither the server nor the store of this tablet is known to have stops every start and release in this browser, on every page and for the next person as well. This also holds where nobody set the tablet up. `unsaved.ts` writes each reading into another storage before it goes out, names those without an answer, and sends it again under its first key when its author is signed in. A manager who may see readings can go on without it, and so can its author after a refusal. That is a decision to go on, and does not void the reading: a request that was on its way can still arrive, and then it counts like any other. The browser itself does not send it again, and lets nobody settle one while it is being sent, as far as it can tell from the clock of the tablet. Everybody else sees only that one waits. Some room is always kept for one more. A browser without it starts nothing, and no reading can be entered there. If the browser denies its storage only after a value was typed, the reading is not sent, the page says so and warns before it closes. After that, nobody but the person knows of it.
- A reading that waits like this stands in the storage of the browser in plain text: the meter, the value, the time, the holds that were known and who read it, and no patient. The screen shows it only to its author and to those who may see readings, but whoever can open the developer tools of the browser can read it until it was answered or settled. It cannot be sealed for its author alone, because every page has to stop for it, also for the next person and on a tablet that nobody set up. After that, only a name stays that does not show the value. An entry that was damaged or changed by hand is never sent, and still stops everything until somebody settles it. The same holds for one that an earlier version kept, because nothing shows whether it was changed. This finds an accident and no attack: whoever can run code of their own in the browser can do there what the signed-in person can do.
- A dialyzer that waits on this tablet cannot be used on it again. What other tablets did in the meantime is unknown, so the server decides about each use when it arrives.

## Setup

1. Serve the application over HTTPS. Browsers refuse the key store on other addresses, except on the same computer.
2. A manager signs in on each tablet, selects the site, and presses "Set this tablet up for offline entries".
3. Do not delete the website data of the browser, and do not use a private window. Both delete unsent entries for good.

Write the code of the tablet, shown at its bottom line, on its back. If it is lost, a manager stops it under "Tablets". That is final. The tablet deletes its list for scanning when it next has a connection. Entries that still wait on it will not count.

## Known gaps

- The short code keeps colleagues apart. It does not protect a stolen tablet, because six digits can be guessed by whoever reads its storage. Turn on the disk encryption and the screen lock of the tablet.
- The regional duty lead gets no message. The tablet tells the person who uses it.
- Whoever has the unlocked tablet and its browser profile can use the key. A stopped tablet without a connection keeps its list until the page is opened again after 72 hours.
- The end of a treatment and a paper sheet are sent as the signed-in person, as from any browser, and do not say which tablet sends them. The tablet asks before each one whether it still counts. If a manager stops it in that moment, or if the person may not scan, such an entry can still count.
- A session that started after the last list is not on it.
- A browser may delete website data when its disk is full. The tablet asks for protection from that, but the browser decides.
- Other tablets cannot see an unsent hold, reading or use.
- Tested with Chromium only. No real tablet, Safari or barcode scanner has been tried.
