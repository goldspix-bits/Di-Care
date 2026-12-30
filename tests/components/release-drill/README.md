# Release drill

Tries to start sessions while a water loop is held, unknown or out of reach, and again after an authorised release. `--suite browser` runs it after the shift, with synthetic data and a fictional limit.

| File | Purpose |
| --- | --- |
| `tools/ci/browser-release.mjs` | The steps, on the real screens and past them |
| `drill.py` | The release, the silent writer, and the check of the final rows |
| `tools/ci/services/witness.py` | The checklist for a clinical witness |

| Situation | On the screen | At the server |
| --- | --- | --- |
| The loop is on hold | Start is disabled | `release_held` |
| The loop's writer is silent | Start is disabled | `release_unknown` |
| The network is gone | An error, and nothing looks started | Nothing arrives |
| A hold came while the network was gone | The same request is refused | `release_held` |
| The other loop has a release | A session starts | Accepted |
| After the authorised release | A session starts | Accepted |

Set `DI_CARE_BROWSER_SCREENSHOT` to a file path to get `release-witness.md` next to it. A later run adds a number to the name and never replaces one that is there. The checklist names the evidence and stays **pending** until a clinical lead has watched the steps and signed it. No automated run can do that.

**Known gaps:** the release in this drill gets its second factor from the test itself. `tests/components/grants` proves the same release with the real one. A tablet that keeps a hold through a restart is covered by `tests/components/sync/verify_device.py`.
