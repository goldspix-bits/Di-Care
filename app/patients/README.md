# Patient references

The register's reference for a patient, such as a hospital number, can be stored encrypted. Each operator has its own keys, in a file that the database and its backups never contain.

Without `DI_CARE_PATIENT_KEYS`, references are stored as they came. Use that only with synthetic data.

## Set up

Make the first key before the operator commits its first roster:

```
python -m app.patients new /secure/patient-keys.json OPERATOR_ID 2027-01 --lookup
```

Give the service the file's path in `DI_CARE_PATIENT_KEYS` and restart it. Keep a copy of the file in a safe place, apart from the database backups. Without it nobody can read the references again, and a backup alone reveals none.

- The named keys encrypt the reference in each imported row, with AES-256-GCM. An encrypted value opens only in the row it was made for.
- `--lookup` makes one more key. It turns a reference into the patient's internal number and protects the fingerprint of a booking, so that neither can be guessed from a list of references. It can never change. The service refuses a roster if the numbers no longer match.

An operator that already has sessions can still add named keys, but no lookup key. Its internal numbers then stay guessable for somebody who has both the database and a list of possible references.

## Change a key

1. Add a key with a new name: `python -m app.patients new /secure/patient-keys.json OPERATOR_ID 2028-01`.
2. Restart the service. New rows use the new key, and the old key still opens older rows.
3. With `DATABASE_URL` set to the account that maintains the tables, run `python -m app.patients reseal /secure/patient-keys.json OPERATOR_ID`. It can be stopped and repeated.

Keep an old key for as long as a backup from its time exists.

## What stays readable

The database needs these for its own rules, so they are not encrypted: session outcomes and reason codes, the booked service and payer codes, dates, and the serials of dialyzers. They are linked only to the patient's internal number. Evidence references, such as a form number, are stored as typed, so staff must not enter a patient's name or number there. The checksum of an imported file is also stored. Encrypt the disk and the backups as well.

A wrong or missing key gives the answer 503, and nothing is shown or saved.
