# Di-Care

Source-available software for running dialysis centres: the roster and the shift, water and machines, dialyzers and stock, billing checks, and a weekly report. It keeps one record of what happened, from the scan at the chair to the invoice.

**This version is for rehearsals with made-up data.** It stores every record as synthetic, and nobody has approved it for the care of patients. It gives no medical advice, and it contains no clinical limits of its own.

## Try it

- Look at the screens now, without a login: <https://goldspix-bits.github.io/Di-Care/>. It plays a recording of made-up data and saves nothing. Its source is on the branch `gh-pages`.
- Start five made-up centres on your own computer with one command, and work with them. [Demonstration](tools/demo/README.md)

## Install it

Set up one server with your own names, passwords and certificates, then practise a shift, a backup and an upgrade. [Install guide](deploy/install/README.md)

## Work on it

Ask before you write code for this project: changes by others need an agreement first.

- [Development setup and checks](docs/development/README.md)
- [Rules for coding agents](AGENTS.md)
- Each folder below `app` has a README with its rules and routes.

## What it tells the project

Nothing, until an administrator has read the notice and agreed. It can be switched off at any time, and this version has no address to send to. [What a report would contain](app/usage/README.md)

## Licence

Di-Care is source-available, not open source. It deals with systems that keep people alive, so it is used with permission.

Under the [PolyForm Free Trial License 1.0.0](LICENSE), you may run it for less than 32 days to see whether it suits you. Everything else, also by a charity or a public hospital, needs a written agreement first. To ask, [open an issue](https://github.com/goldspix-bits/Di-Care/issues/new). Issues are public, so leave out patient and business details.

Copies published before this change, up to release 0.2.0, were under the Apache License 2.0. [Parts by others](docs/legal/THIRD_PARTY.md) keep their own licences. There are also [rules for the name](docs/legal/TRADEMARKS.md).
