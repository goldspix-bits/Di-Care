# View over all centres

The head office opens "All centres" and sees every centre side by side. It can change nothing, and it sees no patient, booking or session.

## Who can use it

Give a person the role `headoffice` at each centre that they should compare, on the People screen or as an [assignment](../identity/README.md). A centre is left out as soon as that access ends there. Nobody else can open this view, also not a manager. With an access service, publish the relationship model again before you sync these assignments.

## What it shows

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
- An action names the owner of the task. If nobody owns it, or the owner left, it names those who hold the role that has to act.

## Route

`GET /api/v1/network` needs `network.read`. It reads one centre after the other, each under its own assignment, and stores nothing. Five centres take less than a second. For hundreds of centres, the figures should be prepared in advance.

Migration 0047 lets administrators give the role on the screen. No other setup is needed.
