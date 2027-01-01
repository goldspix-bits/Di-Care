# Versions

## Next

- The new role `headoffice` compares all centres side by side, by week and by month, and sees what waits for whom. It sees no patient. Migration 0047.
- The head office also has a CEO view and pages for patients, clinical quality, gaps, measures and benchmarks. Their definitions are a proposal, and a clinician has to approve them before real use.
- The head office has a page for finance, one for stock and machines, and one for each centre. It finds how many sessions used a lot. No migration.
- The manager of a centre types totals once a month, such as infections and complaints. Migration 0048.
- The demonstration has made-up names, and can use the free tier of Gemini for made-up pictures and the Monday text. Nothing else can use it.
- A water loop stays unknown until its tablet proves who it is, and only the hold's own release ends it. Migration 0049. A tablet that writes for a loop has to be bound to its centre once more after the upgrade. A hold that an old device client sent before the upgrade can lack the name of who read the meter, so let somebody release it who was not on that shift.
- Only stock that is there is offered: small shortages, held labels and late counts no longer look usable, also not for a session that they were set aside for. Missing labelled units are discarded by their label. A lot becomes unknown when a count arrives that did not know an approved correction, so count it again. Migration 0050.
- In the settings, `variance` is now a list with one entry for each centre. An installation with the old form does not start. Write `operator_id`, `site_id` and `entity_id` into it.
- Reports keep the time zone and the moment they were made for. A manager reads only the weekly reports that they got or made. Migration 0051.
- Access ends at once when its role changes. A tablet proves which one it is when it sends entries and when it fetches its list for an outage. Migration 0052. Open the page once on each tablet after the upgrade, signed in as somebody who gives care, so that its proof is registered.
- Without a key for the operator, an installation stores no roster, walk-in, photo reading or bill file. Make a key before the upgrade if there is none. The new command `reseal` moves what is stored to the current key. Migration 0053. It cannot be taken back once a key change is recorded.
- A backup also keeps when a password ends and what a login may do with its groups. Older backups can still be restored, and their report says what they do not know. Restored files can be read by their owner only.
- The head office pages are much faster after a long history. For many centres, a job can keep their figures ready, see the [install guide](../deploy/install/README.md#many-centres). A station that two billing entities share counts once in a total. Migrations 0054 and 0055.
- A unit that was sent to another place can no longer be labelled again or discarded at the old one. A faulty device can be put away before its replacement is sent. A rate changes from today on, by the date of the centre. A weekly report about the installation that could not be sent for 90 days is cleared, so that it does not hold up the later ones. Migration 0056.
- A dialyzer that the present reuse policy blocks is no longer offered to a tablet for an outage, and no test releases one that reached the present limit. A limit of the water in another unit is not shown beside a meter. Cover that is over takes nobody's own access away. If one manager cannot make the weekly report, the next one does. Migration 0057.
- A tablet set up before it had to prove itself cannot register a secret under 32 characters. Migration 0058.

## 0.2.0

- An installation makes the weekly report of each place by itself. A job looks every quarter of an hour, and makes each report once.
- The screens are wider, the places are in the order of their names, and no label breaks in the middle of a word.
- Upgrade: copy `.env`, `config` and `certs` as the [install guide](../deploy/install/README.md#upgrade) says, and run `sh upgrade.sh`. It adds the password of the new job. Migration 0046 follows at the start.

## 0.1.0

- The first version that can be installed from its own files, for rehearsals with made-up data.
