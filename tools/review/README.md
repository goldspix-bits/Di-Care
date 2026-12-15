# Protected review checks

Run the gate from an administrator-controlled copy of these tools. Set the current directory to the candidate Git checkout. Supply the approved baseline, candidate and allowed paths from the coordinator. A directory rule ends in a slash.

```sh
python /trusted/tools/review/gate.py diff --base "$BASE" --head "$HEAD" --allow app/ --allow tests/
python /trusted/tools/review/gate.py receipt --base "$BASE" --head "$HEAD" --digest "$REPORT_SHA256" --builder "$BUILDER" --reviewer "$REVIEWER" --file "$VERIFIED_RECEIPT"
```

Obtain the receipt through the authenticated reviewer channel. Derive the digest independently from the candidate's CI report. Use canonical lowercase workload IDs. The gate checks the receipt fields after the coordinator authenticates its origin.

For edits to an existing TypeScript test, set `DI_CARE_TYPESCRIPT` to the absolute path to a separately provisioned TypeScript 5.8.3 `lib/typescript.js`. Keep both the compiler and the gate outside the candidate checkout. The diff check compares static pytest function and class names and direct, named Node test registrations. Unsupported Node registrations fail closed. Run the test suites in the isolated build for execution and parameterized-case results.
