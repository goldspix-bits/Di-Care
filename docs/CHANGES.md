# Versions

## 0.2.0

- An installation makes the weekly report of each place by itself. A job looks every quarter of an hour, and makes each report once.
- Upgrade: copy `.env`, `config` and `certs` as the [install guide](../deploy/install/README.md#upgrade) says, and run `sh upgrade.sh`. It adds the password of the new job. Migration 0046 follows at the start.

## 0.1.0

- The first version that can be installed from its own files, for rehearsals with made-up data.
