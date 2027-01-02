# Working on Di-Care

These rules are for coding agents and for people. Di-Care runs dialysis centres: who comes, which machine, what was used, what is billed.

## Always

- Use made-up data only. Keep real patient records, employer material, private plans, credentials and local environment files out of code, tests, logs and screenshots.
- Keep the demonstration on loopback. Its passwords are public.
- Keep every record inside its centre. When a change reads or writes records of a centre, add a test that another centre is refused.
- Show an unknown figure as unknown, never as zero.

## Before you edit

Read [the development guide](docs/development/README.md) and the tests of the component under `tests/components/`. For a bug, write the failing test first.

| Path | What is there |
| --- | --- |
| `app/` | The server, in FastAPI, one folder for each area |
| `web/src/` | The screens, in TypeScript, without a framework |
| `db/migrations/` | One straight chain of database changes |
| `contracts/` | The published API; `web/src/generated/` is made from it, so never edit that by hand |
| `tests/components/` | Tests of one component; `verify_postgres.py` files run against a real database |
| `tools/demo/` | Five made-up centres on one computer |

## Check your work

Use the tool versions in the development guide, from the top folder.

```sh
uv sync --frozen
npm ci --prefix web
uv run --frozen python -m tools.ci check --suite static
uv run --frozen python -m tools.ci check --suite focused --component roster
uv run --frozen python -m tools.ci check --suite regression
```

Put the component you changed in place of `roster`. For changes to start-up or packaging, also follow the [demonstration guide](tools/demo/README.md). Removing its volumes deletes the demonstration data.

## Pull requests

Say what changes for the person who uses it, which commands you ran, what they gave, and which checks you left out. One agent writes, another one reviews: the reviewer gets the exact commit and does not edit it. Passing checks do not replace the review. Update the guides when a command or a requirement changes.
