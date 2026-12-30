import assert from "node:assert/strict";
import test from "node:test";
import {
  formatStockError,
  isByoComplete,
  normalizeCode,
  serialHardStopReason,
} from "./contract.ts";

test("isByoComplete requires all three separate confirmations", () => {
  assert.equal(
    isByoComplete({
      serial_matches: true,
      model_matches: true,
      not_expired: true,
    }),
    true,
  );
  assert.equal(
    isByoComplete({
      serial_matches: true,
      model_matches: false,
      not_expired: true,
    }),
    false,
  );
});

test("serialHardStopReason blocks unavailable, in_use, and exhausted serials", () => {
  const base = {
    serial_id: "id-1",
    serial: "SYN-DZ-001",
    owner: "OPERATOR" as const,
    state: "AVAILABLE" as const,
    version: 0,
    uses: 0,
    max_uses: 1,
    in_use: false,
    patient_id: null,
    item_code: "DZ",
    lot_code: "L1",
    expiry: "2027-01-01",
  };
  assert.equal(serialHardStopReason(base), null);
  assert.match(
    serialHardStopReason({ ...base, state: "DISCARDED" }) ?? "",
    /DISCARDED/,
  );
  assert.match(serialHardStopReason({ ...base, in_use: true }) ?? "", /in use/);
  assert.match(
    serialHardStopReason({ ...base, uses: 1, max_uses: 1 }) ?? "",
    /exhausted/,
  );
});

test("formatStockError marks hard stops with never retry and timeouts as same_key", () => {
  for (const code of [
    "wrong_patient",
    "lot_expired",
    "uses_exhausted",
    "serial_unavailable",
    "release_missing",
    "reuse_not_approved",
  ]) {
    const res = formatStockError({
      status: 409,
      detail: {
        code,
        correlation_id: "00000000-0000-4000-8000-000000000099",
        retry: "never",
        fields: [],
      },
    });
    assert.equal(res.hardStop, true);
    assert.equal(res.retryable, "never");
  }
  const stale = formatStockError({
    status: 409,
    detail: {
      code: "serial_changed",
      correlation_id: "00000000-0000-4000-8000-000000000099",
      retry: "after_refresh",
      fields: [],
    },
  });
  assert.equal(stale.retryable, "refresh");
  assert.equal(formatStockError(new Error("timeout")).retryable, "same_key");
  assert.equal(normalizeCode(" Out of Stock "), "out_of_stock");
});

test("a reason always has the form that the server accepts", () => {
  for (const raw of [
    "2nd label",
    "x".repeat(90),
    `${"a".repeat(63)} b`,
    "Torn",
  ])
    assert.match(normalizeCode(raw), /^[a-z][a-z0-9_]{0,62}[a-z0-9]$/, raw);
  assert.equal(normalizeCode("2nd label"), "reason_2nd_label");
  assert.equal(normalizeCode(" ?! "), "");
});
