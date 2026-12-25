# Versions

## Next

- The new role `headoffice` compares all centres side by side, by week and by month, and sees what waits for whom. It sees no patient. Migration 0047.
- The demonstration has made-up names, and can use the free tier of Gemini for made-up pictures and the Monday text. Nothing else can use it.

## 0.2.0

- An installation makes the weekly report of each place by itself. A job looks every quarter of an hour, and makes each report once.
- The screens are wider, the places are in the order of their names, and no label breaks in the middle of a word.
- Upgrade: copy `.env`, `config` and `certs` as the [install guide](../deploy/install/README.md#upgrade) says, and run `sh upgrade.sh`. It adds the password of the new job. Migration 0046 follows at the start.

## 0.1.0

- The first version that can be installed from its own files, for rehearsals with made-up data.
