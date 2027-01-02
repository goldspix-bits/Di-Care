# Five made-up centres on your computer

Everything in this demonstration is made up: the centres, the people, the patients, the money and the pictures. Each screen says "SYNTHETIC DATA", and so does each page of a report. Its passwords are public. Never enter anything about a real person, and never put it on a network. For a public address, use [the version made for it](public/README.md).

## Start

You need Docker with about 6 GB of memory, and the ports 8080 and 8765 of this computer.

```
docker compose -f tools/demo/compose.yaml up --build --wait --wait-timeout 1200
```

The first start makes eight weeks of work and takes about five minutes. Then open <http://127.0.0.1:8765>.

The data is made for the day of the first start. To start anew for today, remove it first:

```
docker compose -f tools/demo/compose.yaml down --volumes
```

## Logins

The password is `demo-login-` and the login, such as `demo-login-nurse`. Each login works at all five centres.

| Login | Name | What this person does |
| --- | --- | --- |
| nurse | Anjali Pillai | Prepares, starts, scans and ends sessions |
| technician | Suresh Kamble | Readings, faults and running sessions |
| manager | Farida Sheikh | Weekly report, monthly totals, follow-ups, phones and tablets |
| warehouse | Mohan Gowda | Receives, labels and sends stock |
| checker | Lata Bhosale | Decides on corrections of the stock |
| billing | Deepak Arora | Invoices, bills, rates and scheme files |
| approver | Nandini Rao | Approves bills and rates |
| medical | Dr Leela Menon | Decides on the reuse of dialyzers |
| water | Joseph Dsouza | Releases a water loop |
| auditor | Ritu Saxena | Searches who did what |
| headoffice | Vikram Chauhan | Compares all centres, without any patient |
| admin, admin2 | Rohan Sethi, Tara Bose | Give access, and name centres |

Every name is made up. In a demonstration, Dr Leela Menon plays the clinical witness and Rohan Sethi plays the person who installs. Neither can sign for a real one: a real release needs real people who watch it.

Some decisions ask for a second factor. This command shows the code of one person:

```
docker compose -f tools/demo/compose.yaml exec demo python -m tools.demo code approver
```

## A tour

1. **For the chief executive.** Sign in as `headoffice` at any centre and open CEO view. It says how care went in the last full week, what needs a decision and what nobody can tell yet.
2. **Quality and strategy.** Patients and journey shows why Fern loses sessions. Clinical and workforce shows its short shifts and the infection at Dune. Strategy and gaps, KPI library and Benchmarks say what is measured, how, and what is published elsewhere.
3. **Money, stock and one centre.** Finance shows what is not invoiced, how late it is and who pays. On Stock and machines, Coral starts each week with too little tubing, and saline expires soon at Fern. Look up lot `L3-SALINE` there, as for a recall. One centre shows Ember, where repairs take long.
4. **The totals of a month.** Fern has not typed the last month yet. As `manager` at Fern, open Monthly totals and save some numbers. The head office sees them after Refresh.
5. **All centres at once.** Open All centres. The list says what waits, who has to act and how much money is in it. Coral scans less each week, Fern loses many patients, and Ember cannot start a session.
6. **What is wrong this week?** Sign in as `manager` at any centre and open Questions. Ask where scan coverage fell last week. Coral has scanned less each week. The Weekly report shows each session behind the figure. A machine drafted the text above it, and the manager approves or rejects it.
7. **Missing stock.** As `manager`, ask for the largest stock difference of last week. It is at Dune, where tubing is missing at each count. Open Stock there: one correction waits for the `checker`.
8. **A water loop on hold.** At Ember, the water was over its limit. As `nurse`, open Centre: no session can start. Record a good reading, then release the loop as `water`, with a second factor.
9. **A shift.** As `nurse` at Banyan, open the Roster. Two sessions are over, two run, one patient did not come, and Follow-up shows who calls. Pick a session, start it and scan. `SYN-1-0001` and the numbers after it are labels.
10. **Money.** As `billing` at Banyan, open Billing for invoices that differ or are late. A bill with its photo and a new rate wait for the `approver`.
11. **Photos.** As `nurse` at Banyan, open Photos. A label that is hard to read waits for a person.
12. **Devices, transfers, access.** A broken scanner waits for the `warehouse`, tubing is on its way to Dune, and `admin` finds a newcomer and a sixth centre that wait for approval.

The reading of photos, the drafted text and the questions come from a stand-in that only knows made-up pictures and four questions. No WhatsApp account is connected. The monthly totals are made up as well. Only the published figures on Benchmarks are real, and each has a link to its source.

## With Gemini

Google's Gemini can read the photos and draft the Monday text on its free tier. This works in this demonstration only. People at Google may read what the free tier gets, and its terms do not allow clinical use.

1. Create a free key at <https://aistudio.google.com/apikey>.
2. Save the key alone in a text file named `gemini-key.txt`, in a folder named `.di-care-demo` in your home folder. On Windows this is `C:\Users\YOU\.di-care-demo\gemini-key.txt`. Never put it in this repository.
3. Sign in as `nurse`, open Photos and choose `label.png` or `meter.png` from `tools/demo/pictures`. For the text, sign in as `manager` and open the weekly report.

The next photo uses the key, without a new start. Delete the file to go back to the stand-in.

- Only pictures with a hidden mark are sent, and the two in that folder have it. A photo from your phone never leaves this computer.
- The Monday text sends counts of the made-up centres, without names. Questions and the camera always use the stand-in.
- If Gemini is slow, refuses or has reached its daily limit, the stand-in answers. Each result names who gave it.
