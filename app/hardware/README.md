# Tablets, scanners and printers

Every device has an asset tag, a place and a state. When one fails, a case runs until the replacement was tested at the centre and the faulty device is settled. For synthetic installations only.

| Route under `/api/v1/hardware` | Who | Purpose |
| --- | --- | --- |
| `GET ` | Care team, manager, warehouse | Devices of this place, its cases, and tablets that were silent for a day |
| `POST ` | Manager, warehouse | Register a device as in use or as a spare |
| `POST /faults` | Care team, manager | Report a fault, with its time and the diagnosis |
| `POST /faults/{id}/acknowledgement` | Warehouse | Somebody takes care of it |
| `POST /faults/{id}/replacement` | Warehouse | Send a spare of the same kind, with courier and expected time |
| `POST /faults/{id}/test` | Care team, manager of the centre | The replacement works. This closes the case |
| `POST /faults/{id}/settlement` | Manager or warehouse of the centre | The faulty device was returned or put in quarantine |

## Rules

- `late` says that a case missed a target: acknowledged within 30 minutes, and a tested replacement within 24 hours. Both count from the report, also on Sundays.
- The faulty device can be settled before or after its replacement is sent.
- A tablet needs a scan and a sync test, a scanner a scan test, and a printer a print test.
- A warehouse sees the open cases of every place of its operator, with the name of the place and nothing else of it.
- The runtime login has no right to the two hardware tables. It can only call the functions, and each one checks the role again.
- A tablet counts as silent after 24 hours without a list or an entry. Call the centre then. No message is sent.

## Setup

Apply migration 0037 and give the runtime login:

```sql
GRANT SELECT, INSERT, UPDATE (seen_at) ON device_contact TO service;
GRANT EXECUTE ON FUNCTION change_hardware(uuid, text, uuid, jsonb), list_hardware(),
    list_hardware_cases() TO service;
```

**Known gaps:** a device that was repaired at the centre has no step of its own. A replacement that fails its test has none either, so the case stays open: call the depot. Printer supplies are ordinary stock. The asset tag of a tablet is not linked to its code for offline entries, so write both on its back.
