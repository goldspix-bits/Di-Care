# Patient references and bill files

The register's reference for a patient, such as a hospital number, and the photo or file of a bill are stored encrypted. Each operator has its own keys, in a file that the database and its backups never contain.

Without a key for the operator, the service stores no roster, walk-in, photo reading or bill file, and answers 503. Only the isolated local demonstration (`local_demo`) works without keys. `DI_CARE_SYNTHETIC` marks the data as made up and does not change this.

## Set up

Make the first key before the operator commits its first roster:

```
python -m app.patients new /secure/patient-keys.json OPERATOR_ID 2027-01 --lookup
```

Give the service the file's path in `DI_CARE_PATIENT_KEYS` and restart it. Keep a copy of the file in a safe place, apart from the database backups. Without it nobody can read the references again, and a backup alone reveals none.

- The named keys encrypt the reference in each imported row and each bill file, with AES-256-GCM. An encrypted value opens only in the place it was made for.
- `--lookup` makes one more key. It turns a reference into the patient's internal number and protects the fingerprint of a booking, so that neither can be guessed from a list of references. It can never change. The service refuses a roster if the numbers no longer match.

An operator that already has sessions can still add named keys, but no lookup key. Its internal numbers then stay guessable for somebody who has both the database and a list of possible references.

## Change a key

1. Add a key with a new name: `python -m app.patients new /secure/patient-keys.json OPERATOR_ID 2028-01`.
2. Restart the service. New rows use the new key, and the old key still opens older rows.
3. With `DATABASE_URL` set to the account that maintains the tables, run `python -m app.patients reseal /secure/patient-keys.json OPERATOR_ID`. It can be stopped and repeated. It checks each file against the fingerprint from the day it was kept, and stops at one that differs. Each batch is recorded in `key_change`, with the name of the key and a count.
4. `python -m app.patients status` with the same arguments counts what each key sealed and what is not sealed, and changes nothing. Go on when only the new key is left.

Keep an old key for as long as a backup from its time exists. After restoring such a backup, run `reseal` again.

## An installation that ran without keys

What it stored before stays readable, and `status` counts it as not sealed. Make a key, restart, and run `reseal`. PostgreSQL keeps old versions of a row until it cleans up, so then run `VACUUM FULL import_row, evidence_file` while nobody works. Backups from before still hold everything open: make a new one, and destroy the old ones when you no longer need them.

## What stays readable

The database needs these for its own rules, so they are not encrypted: session outcomes and reason codes, the booked service and payer codes, dates, and the serials of dialyzers. They are linked only to the patient's internal number. Evidence references, such as a form number, are stored as typed, so staff must not enter a patient's name or number there. The checksum of an imported file is also stored. Encrypt the disk and the backups as well.

A wrong or missing key gives the answer 503, and nothing is shown or saved.
