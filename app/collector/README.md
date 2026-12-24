# Receive usage reports

This is the project's side of the [usage reports](../usage/README.md). An installation of a dialysis operator does not need it and does not start it. No address exists yet: until the project runs this service and a release names its address, no installation sends anything.

## What it keeps

| Data | How long |
| --- | --- |
| Random number, kind and version of an installation, and when it was first and last seen | Until somebody asks to delete it |
| For each full week: whether scans were used | The same |
| Each single report with the time of its arrival | 90 days |
| Name of an organisation, only after it asked to be registered | Until somebody asks to delete its installations |

It keeps no address of a sender. The commands below also keep it out of the logs. A repeated report changes nothing.

## Set it up

1. Make an empty PostgreSQL 18 database only for this.
2. As its owner: `python -m app.collector prepare`
3. Make one login for the service and give it the role `collector_receiver`. Make one login for each person who works with the registry and give it `collector_staff`. Nobody shares a login. Neither role can read a table.
4. Start the service: `uvicorn app.collector.receive:create --factory --no-access-log`
5. Put a proxy with TLS before it. Switch off its access log, and let it pass only `POST /v1/reports`.
6. Run `python -m app.collector expire` once a day. A new report also deletes the old ones.

Each command and the service take their login from `COLLECTOR_DATABASE_URL`.

## Work with it

| Command | Use |
| --- | --- |
| `python -m app.collector show` | Installations by kind, registered organisations, and the use of scans in each week |
| `python -m app.collector register NAME NUMBER...` | After the administrator of an organisation asked for it, and gave the numbers from the Setup screen |
| `python -m app.collector forget NUMBER` | After a request to delete. Switch the reports off at the installation first, or it appears again |

An installation without a report for a week counts as unknown, not as "no". The table `registry_audit` holds who looked at the registry and who changed it.
