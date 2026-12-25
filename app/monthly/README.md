# Monthly totals

Some figures of a centre are not in the records of its sessions, such as laboratory results, infections, training and complaints. The manager types their totals once a month. No field can hold a name, a reference or a note.

## Before real use

A clinician has to approve these definitions. Until then, every answer says `awaiting_approval`, and the screens say so too. After the approval, change `DEFINITIONS` in `service.py` together with this table.

| Fields | Proposed meaning, always for one calendar month |
| --- | --- |
| `patients`, `catheter_patients` | People on regular dialysis on the last day of the month, and those of them who use a catheter |
| `adequacy_tested`, `adequacy_met` | People with a Kt/V result, and those above 1.4 |
| `haemoglobin_tested`, `haemoglobin_met` | People with a haemoglobin result, and those from 10 to 12 g/dL |
| `catheter_days`, `infections` | One for each day and person with a catheter, and bloodstream infections from a catheter |
| `complications` | Sessions with a serious complication, such as a large fall in blood pressure, bleeding or a transfer to hospital |
| `admissions`, `deaths` | Admissions to a hospital for any reason, and people who died |
| `lab_water_tests`, `lab_water_passed` | Laboratory tests of the water for bacteria or endotoxin, and those within the limits of the laboratory |
| `staff`, `staff_trained` | Clinical staff, and those whose required training is up to date |
| `complaints`, `complaints_closed` | Complaints received in the month, and those of them that are closed |

The levels of Kt/V and haemoglobin are the indicators in the 2026 guidelines of the national dialysis programme of India.

## Rules

- An empty field means that nobody counted. It is never taken as zero.
- The second field of a pair is a part of the first. Both are given, or neither. Only `patients` can stand alone.
- Only the last six full months can be typed. A month that still runs cannot.
- A correction is a new revision. Earlier ones stay in the table `month_total`, which cannot be changed or deleted by the service.
- Nobody checks the totals against records. The head office sees them marked as typed.
- A small number, such as one death, can point to a person whom colleagues know. Only the manager of the centre and the head office can read it.

## Routes

| Route | Action checked | Result |
| --- | --- | --- |
| `GET /api/v1/monthly-totals` | `monthly.read` | The months that can be typed, and the latest revision of each |
| `POST /api/v1/monthly-totals/{month}` | `monthly.record` | Saves a revision. `month` is its first day |

Only the role `manager` has these actions. `previous_revision` is the revision that the person saw, or 0. If somebody else saved meanwhile, the answer is 409 `stale_revision`. Any other month gives 422 `not_a_full_month`. Retries and receipts work as described in `app/sessions/README.md`.

Migration 0048 adds the table. Run the grants in `db/grants/application.sql` again after it.
