import assert from "node:assert/strict";
import test from "node:test";
import { parseScopedPreview } from "./contract.ts";
import {
  PRIOR_GOOD_IMPORT,
  SIX_VALID_ROWS_CSV,
  previewFixtureCsv,
} from "./fixture.ts";

test("parseScopedPreview accepts a valid server ScopedPreview payload", () => {
  const valid = previewFixtureCsv(SIX_VALID_ROWS_CSV, PRIOR_GOOD_IMPORT);
  const parsed = parseScopedPreview(valid);
  assert.equal(parsed.preview.accepted.length, 6);
  assert.equal(parsed.preview.expected, 6);
  assert.equal(parsed.last_good_import?.id, PRIOR_GOOD_IMPORT.id);
});

test("parseScopedPreview accepts null last_good_import", () => {
  const valid = previewFixtureCsv(SIX_VALID_ROWS_CSV, null);
  const parsed = parseScopedPreview(valid);
  assert.equal(parsed.last_good_import, null);
});

test("parseScopedPreview rejects malformed responses", () => {
  assert.throws(
    () => parseScopedPreview(null),
    /Invalid roster preview response/,
  );
  assert.throws(
    () =>
      parseScopedPreview({
        preview: { source: "register" },
        last_good_import: null,
      }),
    /Invalid roster preview payload/,
  );
  const valid = previewFixtureCsv(SIX_VALID_ROWS_CSV, PRIOR_GOOD_IMPORT);
  assert.throws(
    () =>
      parseScopedPreview({
        preview: valid.preview,
        last_good_import: { id: "bad" },
      }),
    /Invalid last_good_import metadata/,
  );
});
