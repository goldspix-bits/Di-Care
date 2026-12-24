# Files of a public scheme

One named officer brings in what the official portal exported, for one state, scheme and billing entity. Set this under `scheme` in the settings (`app/finance/scheme/policy.py`). Without it, nobody can send or read a file.

- `POST /api/v1/scheme-files` takes one CSV file of at most 1 MB with exactly the columns in `files.py`. A file is taken whole or not at all. Files with other columns, such as names of patients, are refused and not stored.
- Every upload is in the log: imported, known already (same source and checksum), or not taken, with the reason and the line.
- `GET /api/v1/scheme-files/{id}` shows the rows as the source gave them. A status is official only at the time that the source gives.
- Rows are never changed, and nothing links them to a session, the stock or an invoice. Eligibility, claims, payments and appeals stay in the official portal.
