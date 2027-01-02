# Di-Care

Open-source software for running dialysis centres: the roster and the shift, water and machines, dialyzers and stock, billing checks, and a weekly report. It keeps one record of what happened, from the scan at the chair to the invoice.

**This version is for rehearsals with made-up data.** It stores every record as synthetic, and nobody has approved it for the care of patients. It gives no medical advice, and it contains no clinical limits of its own.

## Try it

- Look at the screens now, without a login: <https://goldspix-bits.github.io/Di-Care/>. It plays a recording of made-up data and saves nothing. Its source is on the branch `gh-pages`.
- Start five made-up centres on your own computer with one command, and work with them. [Demonstration](tools/demo/README.md)

## Install it

Set up one server with your own names, passwords and certificates, then practise a shift, a backup and an upgrade. [Install guide](deploy/install/README.md)

## Work on it

- [Development setup and checks](docs/development/README.md)
- [Rules for coding agents](AGENTS.md)
- Each folder below `app` has a README with its rules and routes.

## What it tells the project

Nothing, until an administrator has read the notice and agreed. It can be switched off at any time, and this version has no address to send to. [What a report would contain](app/usage/README.md)

## Licence

Apache License 2.0. See [LICENSE](LICENSE), [parts by others](docs/legal/THIRD_PARTY.md) and the [rules for the name](docs/legal/TRADEMARKS.md).
