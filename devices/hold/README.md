# Device lab: local holds

This is a test client for synthetic data. It proves that a hold survives a crash, a restart and a lost connection. It is not an app for a ward: it has no enrolled device, protected key storage or shared-user unlock.

- `store.py` keeps readings, holds and unsent events in a file encrypted with SQLCipher.
- `link.py` sends holds and events, reports contact and reads the state of a loop.

## Rules

- A reading over its limit and its hold are saved together. Tell the person that a reading is saved only after `record` returns.
- Without a current policy for that kind and unit, a reading is kept as `unjudged`. It blocks its loop until a later reading of the same kind can be judged.
- `may_start` is true only with a current answer from the server and no doubt on the device. Never save an answer. The server decides again when the session starts.
- Only a release that the server names clears a hold here.
- A device belongs to one centre. Give it to `Store.create`, or call `bind` once. Without a centre it sends no hold, so its loop stays blocked.
- A hold is sent only with the person who read the meter. Give `recorded_by` to `record`. If the meter names somebody else, the hold names both. After an upgrade from version 1 or 2, `unpublished` can list holds without one. Ask who read the meter, and call `name_recorder`. Until then the loop stays blocked.
- `proof_hash` is what the site registers when it designates the device. `proof` is the secret itself. Never write it down or log it.
- Use `Store.open` for an existing device. A missing file means that holds may be lost, so never replace it with `Store.create`. Set up a new device, and have the site designate it.
- An event keeps its number and identifier until the server gives a final answer. Without one, the device waits longer after every attempt, for at most five minutes.
- Each person's events are sent only while that person is signed in.
- `problems` lists events that somebody has to look at. Nothing removes an event from the file.
- `Store.open` upgrades a file of version 1 or 2 and keeps its key, holds and numbers. An older client cannot open the file afterwards. Readings of version 1 name no meter, so they stay on the device.
- Every device has its own 32-byte key. Never store it beside the file. There is no unencrypted fallback.

The driver is a development dependency. The API image contains neither the driver nor this client.

Run both drills with `python -m tools.ci.services.device`. It needs Docker and takes about a minute, because one of them waits for a real lease to end. The other one crashes two devices with uses of the same dialyzer, and reconnects them in both orders.
