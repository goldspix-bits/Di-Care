# Backup and restore

Saves a whole installation in one encrypted file, restores it into an empty one and compares every row and access rule. It works on Docker Compose projects of this repository and has only been used with synthetic data.

The file holds the application, login and relationship databases, the login roles without their passwords, the configuration files you name, and a list of the secrets that a restore needs. It never holds the value of a secret, except where a configuration file contains one.

## Back up

1. Create a key once: `python -c "import secrets; print(secrets.token_hex(32))" > backup.key`. Keep it apart from the backups. Without it, a backup cannot be opened by anyone.
2. Stop every service except the database: `docker compose -p <project> stop api worker oidc openfga`.
3. Run:

```
python -m tools.recovery backup --project <project> --key-file backup.key \
    --file di-care.dcb --config identity.json --secret <name>
```

Repeat `--config` and `--secret` as needed. Each file needs a name of its own, also if the names differ only in capitals. The backup is refused if another service runs, or if any data or any right of a login changes meanwhile. Start the services again afterwards.

## Restore

1. Write a JSON file with a value for every login and every secret named in the backup, such as `{"scope_reader": "..."}`. Choose new passwords.
2. Start only the database of a new project: `docker compose -p <new> up --wait postgres`.
3. Run:

```
python -m tools.recovery restore --project <new> --key-file backup.key \
    --file di-care.dcb --secrets secrets.json --output restored
```

4. Read `restored/report.json`. It names every difference and shows totals for each operator: sessions, stock, serial uses, stock decisions, holds, open handover tasks, invoices, expenses for each currency, metric runs, digests, audit rows, and the access that was in force when the backup was made. Continue only when `matches` is true.

   `not_recorded` is empty, except for a backup from before version 0.3. Such a backup did not keep when a password ends, nor whether a login may use the rights of its groups. Check both by hand. It also names a rule or a total that the version of the backup did not record yet, such as the views. The tables behind them are compared in any case.
5. Only you can read the files in `restored`. Put the restored configuration in place and let the application read it, start the other services and sign in.

The command ends with an error, before it changes anything, when:

- the key is missing or belongs to another backup, or the file is damaged or incomplete
- a secret has no value
- the destination holds data, runs other services or is the server that was backed up
- a login could ignore the access rules

If it fails later, remove the new project and start again. The backup and the original are not affected.

## Rehearse without a way out

A rehearsal must not send anything. Add `compose.isolated.yaml` whenever you start the new project:

```
docker compose -f compose.yaml -f compose.isolated.yaml -p <new> up --wait postgres
```

Its network has no route to the outside, and no port on your computer leads into it. So run your checks inside the project, with `docker compose -p <new> exec api python ...`. To sign in with a browser, remove the project and restore again without this file.

The integration suite does this on every run. It checks that every container is on the closed network, that both operators see the same rows as before and none of the other's, that login works with the same signing keys, and that one changed role, right, view, relationship, key, setting or stock movement is reported.

## Limits

- The restore opens the backup in a temporary folder on this computer and deletes it afterwards. Use an encrypted disk.
- Work saved after the backup is not in it. A device can still hold readings from that time.
- Access that was revoked after the backup works again in the restored copy. Before anybody signs in, repeat every revocation, ended cover and release decision made since `taken_at`.
- Everybody has to sign in again.
- This rehearses a restore. It does not replace one done by a second operator on another host.
