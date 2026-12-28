# Install Di-Care on one server

This guide takes an administrator from an empty server to a first centre, and through a backup, an upgrade and a restore. You need no account with the project and no help from it.

**Use made-up data only.** This version stores every record as synthetic, and every screen says so. It is meant for a rehearsal, not for the care of real patients.

## What you need

| Need | Detail |
| --- | --- |
| Server | Linux, 4 processors, 8 GB of memory, 40 GB of encrypted disk |
| Software | Docker Engine with Compose 2.24 or newer, `openssl`, and [uv](https://docs.astral.sh/uv/) for backups |
| Two names | One for the application and one for the sign-in, such as `care.example` and `login.care.example`. Both lead to this server in your network |
| Port | 443, from your own network only. Nothing else is open |
| Second factor | An authenticator app for each person who approves something |

The disk has to be encrypted. The application encrypts patient references and files of bills itself, but not session outcomes, reasons, booked services, payers and dates, nor which dialyzer belongs to which patient number. Only the encrypted disk, the encrypted backup and the access rules protect those. [Details](../../app/patients/README.md)

The first build downloads its parts from public registries. After that, only the job for usage reports can reach the internet.

## 1. Make the settings

Unpack the release and go to its folder `deploy/install`. Then run this with your two names:

```
sh secrets.sh care.example login.care.example
```

It makes three things and never changes what exists:

| File | Content |
| --- | --- |
| `.env` | The passwords of this installation. Keep it secret |
| `config/care.json` | The settings of the application, without secrets. [What it can hold](../../app/identity/README.md#configuration) |
| `certs/` | A certificate for both names, from an authority of your own |

Each device has to trust `certs/ca.crt`. Move `certs/ca.key` to a safe place away from the server. If you have certificates of your own, replace `certs/site.crt` and `certs/site.key`, and put the certificate of their authority into `certs/ca.crt`. The certificate from `secrets.sh` ends after 397 days.

## 2. Start the sign-in and make two administrators

```
docker compose up -d --build --wait --wait-timeout 600 postgres oidc proxy
docker compose run --rm setup account asha.admin Asha Example
docker compose run --rm setup account bela.admin Bela Example
```

Each account needs two people, and no person can hold both. For each one, the command shows an account ID, a first password and the key for the authenticator app. Hand these over in person, then clear the screen. The person chooses a new password at the first sign-in.

## 3. Make the first centre

Copy the sample and change it to your centre:

```
cp centre.example.json config/centre.json
```

| Field | Meaning |
| --- | --- |
| `site_code` | The code of the site, as in the roster files |
| `entity_code` | The organisation that sends the bills |
| `loops` | Each water loop with its stations |
| `limits` | The limits that your medical director approved. The values in the sample are only an example |
| `release_minutes` | How long a release of the loop counts |
| `meters` | Other meters that somebody reads |

Then:

```
docker compose run --rm setup first /config/centre.json --admin asha.admin --admin bela.admin
docker compose up -d --build --wait --wait-timeout 600
```

The first command also makes the keys that encrypt patient references and files of bills. Save them now, away from the server and from the backups. Without them nobody can read either again.

```
docker compose cp api:/keys/patient-keys.json patient-keys.json
```

Open `https://care.example` and sign in as one of the two administrators.

## 4. Set up the centre on the screen

1. **Setup**: read what the installation would tell the project, and leave it on or switch it off. Until you choose, nothing is sent. Then choose the name, colour and logo.
2. Make an account for each person, as in step 2.
3. **People**: ask for access with the account ID and the role. The other administrator approves it, with the second factor. [All roles](../../app/people/README.md)
4. **Deliveries**, as warehouse: add your items, then the first delivery with a label for each dialyzer.
5. No screen makes a kit yet. Add it to `config/centre.json`, with the codes of your items, and run the command below. It adds what is missing and never changes what is there.

```
"kits": [{ "code": "STANDARD", "items": { "TUBING": 1, "SALINE": 2 } }]
```

```
docker compose run --rm setup equip /config/centre.json
```

## 5. Practise a shift

Use made-up patients. The roster is a CSV file with these columns:

```
source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code
PRACTICE-1,SYN-1,2026-12-24,AM,MADE-UP-1,HD,SELF
```

1. The technician opens Centre and records a water reading. No session can start yet.
2. The person with the role for water releases the loop, with the second factor.
3. The nurse opens Roster, chooses the file and commits it.
4. The nurse picks the session and the station, confirms the patient and starts.
5. The nurse scans the dialyzer, adds the supplies and saves, then ends the session.

## Many centres

The head office reads every centre each time it opens a page. If that becomes slow, let a job keep the figures ready:

1. Add `"head_office": "prepared"` to `config/care.json`.
2. Add `COMPOSE_PROFILES=many-centres` to `.env`.
3. Run `docker compose up -d --wait`, and then `docker compose restart api`.

Each page then says from when its figures are. To go back, run `docker compose rm --stop --force figures`, remove both lines, and run `docker compose restart api`.

## Back up

The backup is one encrypted file with both databases. Make its key once, and keep it away from the backups:

```
openssl rand -hex 32 > backup.key
```

Stop everything except the database, back up, and start again:

```
docker compose stop $(docker compose ps --services | grep -v postgres)
uv run --frozen --project ../.. --directory ../.. python -m tools.recovery backup \
    --installation deploy/install --key-file deploy/install/backup.key \
    --file deploy/install/di-care.dcb --config deploy/install/config/care.json
docker compose up -d --wait
```

Copy the file to another place. During this time, use paper.

## Upgrade

1. Back up, as above. There is no way back to an earlier version except through this backup.
2. Unpack the new release beside the old one. Copy `.env`, `config` and `certs` from the old `deploy/install` into the new one.
3. In the new folder, run:

```
sh upgrade.sh
docker compose up -d --build --wait --wait-timeout 600
```

The start first changes the tables, all in one step, and then the rights of the logins, in a second one. If either fails or is cut off, for example by a power cut, that step leaves nothing behind and the application does not start. Read `docker compose logs prepare`, and run the same command again.

To go back, remove the new installation and restore the backup with the old release.

## Restore on an empty server

You need the backup, `backup.key`, `patient-keys.json`, the certificates, and the line `SIGN_IN_PASSWORD` from the old `.env`.

1. Unpack the release that made the backup and do step 1 of this guide, with the same two names. Put your saved certificates into `certs`. Put the old line `SIGN_IN_PASSWORD` into the new `.env`. The other passwords can be new.
2. Start an empty database:

```
DI_CARE_EMPTY=1 docker compose up -d --wait postgres
```

3. Restore. The command compares every row, right and rule with the backup:

```
uv run --frozen --project ../.. --directory ../.. python -m tools.recovery restore \
    --installation deploy/install --key-file deploy/install/backup.key \
    --file deploy/install/di-care.dcb --output deploy/install/restored
```

4. Go on only if it reports that everything matches. Copy `restored/care.json` to `config/care.json`, run `chmod 644 config/care.json` so that the application can read it, and put the patient keys back:

```
docker compose run --rm --no-deps -v ./patient-keys.json:/from.json:ro --entrypoint sh setup \
    -c "cp /from.json /keys/patient-keys.json && chown 10001:10001 /keys/patient-keys.json && chmod 600 /keys/patient-keys.json"
```

5. Start everything: `docker compose up -d --build --wait --wait-timeout 600`.
6. Before anybody works, end again every access that was ended after the backup.

If this copy will run beside the original, give it a number of its own first: `docker compose run --rm --no-deps usage python -m app.usage.send --renew`.

[More about backups](../../tools/recovery/README.md)

## Check your installation

- `docker compose ps` shows every service as running, and `prepare` as finished.
- Another computer reaches port 443 of the server and no other port of Di-Care.
- `https://login.care.example/admin` answers 404. The administration of the sign-in is not open to your network.
- Somebody without access at a place cannot choose it after signing in.

## Known limits

- One server and one process of the application. If the server stops, use paper.
- Rates and the limit for stock differences belong in `config/care.json`. Without them, billing and counts ask a person to look.
- A lost second factor needs a new account.
- The images are built on your server from pinned parts. The project does not publish finished images yet.
