# Replay a synthetic history

`python -m tools.replay INPUT OUTPUT --value-threshold-inr 2000` runs the billing, stock and weekly rules of the application over old synthetic records. It reads files only. It has no database, so nothing here can change live data.

INPUT holds `bookings.jsonl`, `rates.jsonl` and `stock.jsonl`. Any other file or folder in it stops the run, so that expected answers cannot get in by mistake. Compare the results with the answers in a separate place, and do not adjust rules to a set that you keep for the final evaluation.

OUTPUT must not exist. It appears with all files or not at all:

| File | One line or part for each |
| --- | --- |
| `billing.jsonl` | Delivered booking. See `app/finance/comparison/README.md` |
| `stock.jsonl` | Stock count. See `app/stock/counts/README.md` |
| `weekly.jsonl` | Site and week. See `app/reporting/metrics/README.md` |
| `report.json` | Totals, the metric definition, and the SHA-256 of every input and result |
| `report.pdf` | The same totals to read or print |

The same input always gives the same bytes. The parts can also run alone, such as `python -m tools.replay.stock`.

A replay shows how the rules decide. It is no evidence of an improvement at a real centre.
