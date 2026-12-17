# Exporting synthetic observations

Run `python -m tools.evaluation challenge.json < observations.ndjson` to write a single JSON report to stdout. A malformed or incomplete stream exits with status 1, emits a generic diagnostic to stderr and writes no report.

Version 1 accepts a UTF-8 challenge object up to 256 KiB. Supply exactly these fields.

| Field | Value |
| --- | --- |
| version | Integer 1 |
| run | Fresh canonical lowercase UUIDv4 |
| revision | 40 lowercase hexadecimal digits |
| image | 64 lowercase hexadecimal digits |
| cases | Ordered array of 1 to 4,096 distinct canonical lowercase UUIDv4 values |

Each UTF-8 input line is a JSON object with exactly three fields. Its run equals the challenge run. Its case identifies one requested measurement. Its value is a signed 32-bit integer. Encode one measurement per case and provide every case exactly once. Lines may arrive in any order and are limited to 1,024 bytes including their terminator. Duplicate JSON keys are invalid.

The report contains version, run, revision, image and an observations array in challenge order. Each observation contains the original run, case and value. Use only synthetic metrics and reviewer-issued opaque IDs. A numeric value alone cannot establish the meaning, origin or sensitivity of a measurement.

The report describes what the input stream supplied. An independent reviewer must establish provenance, bind the report to its own candidate and fresh challenge, verify actual execution, and compare measurements with independently held expectations. This exporter has no signing, identity verification, durable replay tracking or release authority.
