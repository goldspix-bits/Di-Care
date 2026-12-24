# Rehearse a release

`python -m tools.rehearsal run OUT --inputs train=FOLDER --inputs validation=FOLDER --value-threshold-inr 2000` rehearses the commit that is checked out. It needs Docker and the web packages (`npm ci --prefix web`), takes about fifteen minutes and uses synthetic data only. OUT must not exist and must be outside this copy. A copy with changes is refused.

It replays both histories, runs the named tests and the integration and browser suites, and then looks for the evidence of every scenario in `tests/system/scenarios.json`.

| Status | Meaning |
| --- | --- |
| `shown` | The suite ended well, and its own output has the evidence |
| `missing` | The suite failed, or the evidence is not in its output. The command exits with 1 |
| `pending` | Everything that a program can show was shown. Something named still needs a person or a feature |

OUT holds the logs, the replay results, `evidence.json` with the revision and all hashes, and `operator-checklist.md`. Another operator fills in that checklist without help from the builders. This program never marks a demonstration or a witness as done.

## The locked evaluation

`python -m tools.rehearsal locked INPUT OUT --evidence evidence.json` replays inputs that nobody used before. Only the person who releases runs it, once, after everything is frozen.

- It accepts only the revision that the evidence names, and only if no scenario is missing.
- It refuses inputs that the rehearsal used, and a folder that holds anything but the three input files. It never sees an answer.
- It writes `opened.json` before it starts. If it stops, that note stays.

Do not change code or limits after you have seen these results. Use new inputs if you do. The comparison with the answers happens elsewhere, by somebody else.

## Adding a scenario

Name the suite, the exact line or test that shows it, and the file that has it. The line must come after the last assertion of its proof. Put what cannot be shown yet under `pending`, with the reason.
