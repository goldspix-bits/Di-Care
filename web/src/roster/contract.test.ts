import assert from "node:assert/strict";
import test from "node:test";
import {
  formatApiFailure,
  isLoopReleased,
  normalizeReasonCode,
  parseScopedPreview,
} from "./contract.ts";

test("parseScopedPreview accepts valid preview and rejects malformed payloads", () => {
  const valid = {
    preview: {
      source: "register",
      checksum: "a".repeat(64),
      expected: 1,
      accepted: [
        {
          line: 2,
          key: {
            operator_id: "00000000-0000-4000-8000-000000000001",
            site_id: "00000000-0000-4000-8000-000000000002",
            entity_id: null,
            source: "register",
            source_booking_id: "B1",
          },
          service_date: "2026-12-29",
          shift_code: "A",
          patient_ref: "P1",
          booked_service: "SYN_SERVICE",
          payer_code: "SYN_PAYER",
        },
      ],
      duplicates: [],
      rejected: [],
    },
    last_good_import: null,
  };
  assert.equal(parseScopedPreview(valid).preview.accepted.length, 1);
  assert.throws(
    () => parseScopedPreview(null),
    /Invalid roster preview response/,
  );
  assert.throws(
    () => parseScopedPreview({ preview: {}, last_good_import: null }),
    /Invalid roster preview payload/,
  );
});

test("isLoopReleased allows only released readiness", () => {
  assert.equal(isLoopReleased("released"), true);
  assert.equal(isLoopReleased("held"), false);
  assert.equal(isLoopReleased("stale"), false);
  assert.equal(isLoopReleased("unknown"), false);
});

test("normalizeReasonCode converts free text to lowercase code", () => {
  assert.equal(normalizeReasonCode(" Patient Request! "), "patient_request");
  assert.equal(normalizeReasonCode("   "), "");
});

test("formatApiFailure maps sessions 1.0.0 error codes and retry semantics", () => {
  assert.equal(
    formatApiFailure({
      status: 409,
      detail: {
        code: "release_held",
        correlation_id: "00000000-0000-4000-8000-000000000099",
        retry: "never",
        fields: [],
      },
    }).retryable,
    "never",
  );
  assert.equal(
    formatApiFailure({
      status: 409,
      detail: {
        code: "release_unknown",
        correlation_id: "00000000-0000-4000-8000-000000000099",
        retry: "never",
        fields: [],
      },
    }).retryable,
    "never",
  );
  assert.equal(
    formatApiFailure({
      status: 409,
      detail: {
        code: "release_stale",
        correlation_id: "00000000-0000-4000-8000-000000000099",
        retry: "after_refresh",
        fields: [],
      },
    }).retryable,
    "refresh",
  );
  assert.equal(
    formatApiFailure({
      status: 409,
      detail: {
        code: "stale_version",
        correlation_id: "00000000-0000-4000-8000-000000000099",
        retry: "after_refresh",
        fields: [],
      },
    }).retryable,
    "refresh",
  );
  assert.equal(
    formatApiFailure({
      status: 409,
      detail: {
        code: "command_conflict",
        correlation_id: "00000000-0000-4000-8000-000000000099",
        retry: "never",
        fields: [],
      },
    }).retryable,
    "never",
  );
  assert.equal(formatApiFailure(new Error("timeout")).retryable, "same_key");
});
