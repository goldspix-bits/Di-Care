# Audit search

Shows an auditor who read or did what at one place. It shows no content: only the person, the time, the name of the action, the record and whether it was allowed.

| Route | Purpose |
| --- | --- |
| `GET /api/v1/audit` | Search reads and commands, the newest first, 100 at a time |

| Filter | Meaning |
| --- | --- |
| `since`, `until` | The period. At most 92 days, and the last seven days if left out |
| `person` | Who did it |
| `object_ref` | An identifier in the path of a read, or in the content of a command. A path that takes any text, such as the code of a shift, is not kept |
| `patient` | Every session and dialyzer of this patient |
| `refused_only` | Only what was refused |
| `before` | The `next` of the page before |

Only the `auditor` role searches, and it has no other action. The search leaves an audit row like every read. An assignment covers one site and entity, ends at its `expires_at`, and cannot be delegated.

## Limits

- Lists that name several patients, such as the roster, are recorded without a patient. A patient search does not find them.
- A refused command is `unknown`. Its content was never accepted, so it was not kept.
- Sign-in, sign-out and somebody without a present assignment leave no row.
- Nothing is ever removed. Decide how long to keep the rows, because there is no rule for that yet.
- There is no export.

## Setup

1. Apply migration 0026. The owner of the function must be able to read both audit tables despite their row policies, like the owner that applies the other migrations. If not, every search fails, instead of finding nothing.
2. Give the runtime login EXECUTE on `public.search_audit`. It must not get SELECT on `read_audit` or `event_audit`.
3. Publish the relationship model again, and approve an assignment with the relation `auditor` for each auditor. See the [identity guide](../identity/README.md).
4. Do not log request URLs. The filters are in them.
