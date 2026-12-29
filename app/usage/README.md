# Reports about an installation

An installation can tell the project that it exists, which version it runs, and whether it scans dialyzers. This helps the project to see which versions need support. An administrator decides, on the Setup screen.

**This version has no address, so it sends nothing.** [What the project would keep](../collector/README.md)

## What is sent

| Field | Meaning |
| --- | --- |
| `schema_version` | 1 |
| `deployment_id` | A random number, made at the installation |
| `deployment_type` | `managed` or `self_hosted` |
| `release` | The version |
| `event` | `install`, `upgrade` or `week` |
| `week_start` | Only for `week`: the Monday of the last full week, in UTC |
| `scan_used` | Only for `week`: whether one completed session had a verified dialyzer scan. Synthetic sessions do not count |

Nothing else is sent: no patients, staff, sessions, numbers of scans, or names of computers and organisations.

## When

Nothing is sent until an administrator has seen the notice on the Setup screen and continued, or until the configuration of an unattended setup says `on`. After that, one report goes out for the installation, one after each upgrade, and one for each full week.

Switching off works at once. Reports that still wait are cleared and never sent. So is a weekly report that could not be sent for 90 days. After switching on again, the first weekly report covers the next full week.

## Set it up

1. Apply 0045.
2. Create a database login only for this job. Give it the rights in `db/grants/usage.sql`, with its name in the place of `{role}`. It can read no table.
3. Run it beside the application, with the login in `USAGE_DATABASE_URL`:

```
python -m app.usage.send --every 3600
```

If it stops or gets no answer, the application is not affected.

| Variable | Value |
| --- | --- |
| `DI_CARE_USAGE_REPORTING` | `off` always switches off. `on` counts as the decision only if nobody has decided yet. Leave it out to let an administrator decide |
| `DI_CARE_DEPLOYMENT_TYPE` | `self_hosted` (default) or `managed` |
| `DI_CARE_USAGE_URL` | Another `https` address |

Give the same values to the application and to this job.

## Restore and copy

A restored installation keeps its number and its choice. Before you start this job on a copy that runs beside the original, run `python -m app.usage.send --renew`. The copy then gets its own number, and asks its administrator again.
