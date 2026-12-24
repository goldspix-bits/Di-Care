# Device lab: local holds

This is a test client for synthetic data. It proves that a hold survives a crash, a restart and a lost connection. It is not an app for a ward: it has no enrolled device, protected key storage or shared-user unlock.

- `store.py` keeps readings and holds in a file encrypted with SQLCipher.
- `link.py` sends holds, reports contact and reads the state of a loop.

## Rules

- A reading over its limit and its hold are saved together. Tell the person that a reading is saved only after `record` returns.
- Without a current policy for that kind and unit, a reading is kept as `unjudged`. It blocks its loop until a later reading of the same kind can be judged.
- `may_start` is true only with a current answer from the server and no doubt on the device. Never save an answer. The server decides again when the session starts.
- Only a release that the server names clears a hold here.
- Use `Store.open` for an existing device. A missing file means that holds may be lost, so never replace it with `Store.create`. Set up a new device, and have the site designate it.
- Every device has its own 32-byte key. Never store it beside the file. There is no unencrypted fallback.

The driver is a development dependency. The API image contains neither the driver nor this client.

Run the drill with `python -m tools.ci.services.device`. It needs Docker and takes about 40 seconds, because it waits for a real lease to end.
