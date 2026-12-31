# Files of bills

A photo or PDF of a maintenance bill, and what a person read on it.

- `POST /api/v1/evidence` keeps one file of at most 5 MB. Its type is taken from its first bytes: JPEG, PNG, WebP or PDF. The page draws a photo again before sending it, which removes the place where it was taken.
- The file is sealed with the operator's key (see `app/patients/keys.py`) and bound to its own id. Without a key for the operator, nothing is stored and the answer is a 503. Only an installation for made-up data goes without a key.
- `GET /api/v1/evidence/{id}` gives the original to anybody who may read expenses at that place.
- An expense may carry `facts`: the supplier, the date, the machine, and the id of its file. `GET /api/v1/expense-details` shows them, and names up to five other expenses with the same file, or with the same supplier and amount within ten days. A likeness is a hint for the approver. It refuses nothing.
- Files and facts are never changed or deleted.
