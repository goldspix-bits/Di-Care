# Pages of the head office

The head office sees every centre side by side. It can change nothing, and it sees no patient, booking or session.

## Who can use it

Give a person the role `headoffice` at each centre that they should compare, on the People screen or as an [assignment](../identity/README.md). A centre is left out as soon as that access ends there. Nobody else can open this view, also not a manager. With an access service, publish the relationship model again before you sync these assignments.

## Pages

| Page | Content |
| --- | --- |
| CEO view | Six signals, the first task of each kind, each centre at a glance, money in short, and what nobody can tell yet |
| All centres | All tasks and the figures of sessions, scans, invoices, stations and use. See below |
| One centre | Every figure of one centre beside all centres and the best one, with its tasks, stock, machines and money |
| Finance | Amounts of each centre, how late the missing invoices are, payers, and why invoices differ |
| Patients and journey | From the booking to the next step, the reasons of missed sessions, and how lost sessions are followed up |
| Clinical and workforce | Length of sessions, staff, water, stations and dialyzers, with the totals that each centre types |
| Stock and machines | What is in stock and how long it lasts, what expires, the sessions that used a lot, and repairs |
| Strategy and gaps | What has a figure and what does not, where centres fall short, and what to do first |
| KPI library | What each measure says, how it is worked out, where it comes from, and the role that should answer for it |
| Benchmarks | Our best centre, and published figures with their source and limits |

The measures are in `web/src/network/library.ts` and the published figures in `references.ts` beside it. Both are proposals. The medical director, nursing, finance and operations have to approve the definitions before real use, and no page sets a target. Read a source again before you change a published figure.

A measure that is not recorded is named as a gap, and never shown as zero. "Counted" and "typed" are always marked, because nobody checks typed totals against records. See the [monthly totals](../monthly/README.md).

## What "All centres" shows

| Part | Content |
| --- | --- |
| Last full week in short | Sentences that are made from the figures below, without an AI service |
| What needs action | Everything that waits, in order: safety, money, then routine. Within one kind, the longest wait comes first |
| Centres side by side | One week or month, with a column for each centre and one for all |
| How it changed | A small chart for each centre, over 9 weeks or 6 months, all on the same scale |

## How it counts

- A session belongs to the day on which care started, on the calendar of the site. The scans are counted as in the [weekly figures](../reporting/metrics/README.md), and the target is more than 95 of 100 delivered sessions.
- A sum over centres adds the counts. It never takes the mean of percentages.
- "Unknown" means that a centre recorded nothing to count. It is not zero.
- Money comes from the [comparison of invoices](../finance/comparison/README.md) and from approved expenses. Each currency has rows of its own. Too little and too much are never set off against each other.
- Machine use is the number of sessions for each station on a day with care, and the hours with a station out of use.
- A counter such as electricity adds what it gained since the reading before. A counter that went back adds nothing.
- The reason that a nurse typed stays at the centre. `causes.py` sorts it into a few fixed groups by its words, and "other" is for the rest.
- A day is short if the stock at its start did not cover the bookings of that day. Only items that every kit in use contains count. A delivery on the same day comes too late for it, and expired lots are left out. A lot on hold still counts, because the holds of the past are not looked at. Dialyzers are not in a kit, so they are not judged.
- Usable stock lasts as many days as the sessions of the last 28 days would need. The value of a lot comes from the last count that gave a cost.
- A session used a lot if its kit or its dialyzer came from it, also when the dialyzer was used again. Stock that was opened and thrown away is not counted. The answer has the number of patients and never who they are.
- Late invoices are sorted by the days since the due day, as of today.
- A session counts as four hours from 240 minutes between the recorded start and end.
- Three sessions a week is what was booked, over full weeks only. The product does not know what a doctor prescribed.
- A person counts once for each centre and billing entity in a period.
- Two billing entities at one site can share stations. A total counts such a station once, and the site as one centre.
- A day of care has every water check if each check of each loop in use has a reading on that day.
- An action names the owner of the task. If nobody owns it, or the owner left, it names those who hold the role that has to act.

## Routes

`GET /api/v1/network` and the four below it, `/care`, `/money`, `/supply` and `/lots?lot_code=`, need `network.read`. Each reads one centre after the other, each under its own assignment. With a year of records, this takes a fraction of a second for each centre.

For many centres, `app.jobs.network` keeps the figures of each centre ready, and `"head_office": "prepared"` in the settings lets the first four pages read them. The job and the live pages share their code. It makes a centre again after a new record, after midnight, and at least once an hour. A stored figure holds no reference to a patient. Access is still decided for each centre at the moment of reading. The page says from when its oldest figures are, and how many centres are not ready. To go back, set `live`: nothing depends on the stored figures, and they can be deleted at any time.

Readers of exactly the same centres share one answer for a minute, so a page can be up to a minute older than the figures of the job. Who may see which centre is still asked for every reader.

Migration 0047 lets administrators give the role on the screen. No other setup is needed.
