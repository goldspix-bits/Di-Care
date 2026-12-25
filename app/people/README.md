# People and access

Administrators of a place decide on a screen who may work there, in which role and until when. A place is one site with one entity, or a site without one.

| Route | Purpose |
| --- | --- |
| `GET /api/v1/people` | Who may work here, and what waits for a decision |
| `POST /api/v1/access-requests` | Ask for access for one account |
| `POST /api/v1/head-office-requests` | Ask for the read-only role of the head office |
| `POST /api/v1/access-requests/{id}/decision` | Approve or reject, with a second factor |
| `POST /api/v1/access-grants/{id}/end` | End access at once |

## Rules

The database holds these rules. The service cannot change an assignment in any other way.

- Every grant needs two people. Whoever asked, whoever gets the access, and anybody who covers for one of them cannot approve it. The approval needs a fresh second factor for this request.
- Access lasts at most 366 days, starts at most 92 days ahead, and never before its approval. Ask for a renewal in time. An administrator may ask for their own.
- One person has one role at one place at a time. To change a role, end the old one or let the new one start when it ends.
- One administrator is enough to end access. It counts on the next request. Nobody ends their own, so that a place does not lose its last administrator by a command.
- An administrator sees and changes their own place only, and gets no access to care, stock, money or the audit by it. This role cannot be covered.

Nothing is ever changed or removed. Requests, decisions and ends keep who and why, and the audit search shows them.

## Setup

1. Apply migration 0028. Its functions run as the owner of the tables.
2. Give the runtime login EXECUTE on `account_assignments`, `request_access`, `decide_access`, `end_access` and `list_access`. It gets no right on the tables.
3. Set `"assignments": "database"` in the server file and leave `bindings` out. Each assignment then counts with its `relation` as the role. Without this setting, the file still decides who gets in, and access that is given on the screen does nothing.
4. Name at least two administrators for each place, with the database login that provisions assignments. This works only while the place has none.

   ```
   python -m app.people.first --operator ID --site ID --entity ID \
       --issuer https://accounts.example/realms/demo --account SUB --account SUB
   ```

5. Configure the second factor. Without it, nobody can approve anything.
6. With the relationship service, publish the model again and keep `python -m app.identity.sync --every 60` running, with the login that provisions assignments. New access waits until the next pass. An end never waits.

## Limits

- The account itself is made in the sign-in service. Copy its ID, the `sub`, from there.
- If every administrator's access runs out, name new ones with the command in step 4.
- Cover for a colleague is still set up with the database login.
- A name is shown only here. Other screens and the audit show the ID of the person.
