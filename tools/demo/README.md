# Five made-up centres on your computer

Everything in this demonstration is made up: the centres, the people, the patients, the money and the pictures. Each screen says "SYNTHETIC DATA", and so does each page of a report. Its passwords are public. Never enter anything about a real person, and never put it on a network.

## Start

You need Docker with about 6 GB of memory, and the ports 8080 and 8765 of this computer.

```
docker compose -f tools/demo/compose.yaml up --build --wait --wait-timeout 1200
```

The first start makes three weeks of work and takes some minutes. Then open <http://127.0.0.1:8765>.

The data is made for the day of the first start. To start anew for today, remove it first:

```
docker compose -f tools/demo/compose.yaml down --volumes
```

## Logins

The password is `demo-login-` and the login, such as `demo-login-nurse`. Each login works at all five centres.

| Login | What this person does |
| --- | --- |
| nurse | Prepares, starts, scans and ends sessions |
| technician | Readings, faults and running sessions |
| manager | Weekly report, follow-ups, phones and tablets |
| warehouse | Receives, labels and sends stock |
| checker | Decides on corrections of the stock |
| billing | Invoices, bills, rates and scheme files |
| approver | Approves bills and rates |
| medical | Decides on the reuse of dialyzers |
| water | Releases a water loop |
| auditor | Searches who did what |
| admin, admin2 | Give access, and name centres |

Some decisions ask for a second factor. This command shows the code of one person:

```
docker compose -f tools/demo/compose.yaml exec demo python -m tools.demo code approver
```

## A tour

1. **What is wrong this week?** Sign in as `manager` at any centre and open Questions. Ask where scan coverage fell last week. Coral has scanned less each week. The Weekly report shows each session behind the figure. A machine drafted the text above it, and the manager approves or rejects it.
2. **Missing stock.** As `manager`, ask for the largest stock difference of last week. It is at Dune, where tubing is missing at each count. Open Stock there: one correction waits for the `checker`.
3. **A water loop on hold.** At Ember, the water was over its limit. As `nurse`, open Centre: no session can start. Record a good reading, then release the loop as `water`, with a second factor.
4. **A shift.** As `nurse` at Banyan, open the Roster. Two sessions are over, two run, one patient did not come, and Follow-up shows who calls. Pick a session, start it and scan. `SYN-1-0001` and the numbers after it are labels.
5. **Money.** As `billing` at Banyan, open Billing for invoices that differ or are late. A bill with its photo and a new rate wait for the `approver`.
6. **Photos.** As `nurse` at Banyan, open Photos. A label that is hard to read waits for a person.
7. **Devices, transfers, access.** A broken scanner waits for the `warehouse`, tubing is on its way to Dune, and `admin` finds a newcomer and a sixth centre that wait for approval.

The reading of photos, the drafted text and the questions come from a stand-in that only knows made-up pictures and four questions. No AI service and no WhatsApp account is connected.
