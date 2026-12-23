import assert from "node:assert/strict";
import test from "node:test";
import { parseScanReceipt } from "./contract.ts";

test("parseScanReceipt accepts valid saved, pending, and rejected receipts", () => {
  const saved = parseScanReceipt({
    requestId: "req-1",
    status: "saved",
    receivedAt: "2026-12-19T08:00:00Z",
  });
  assert.equal(saved.status, "saved");
  assert.equal(saved.requestId, "req-1");

  const rejected = parseScanReceipt({
    requestId: "req-2",
    status: "rejected",
    reason: "barcode_noncompliant",
    duplicateOfRequestId: "req-1",
  });
  assert.equal(rejected.status, "rejected");
  assert.equal(rejected.duplicateOfRequestId, "req-1");
});

test("parseScanReceipt rejects malformed responses", () => {
  assert.throws(() => parseScanReceipt(null), /Invalid scan receipt response/);
  assert.throws(
    () => parseScanReceipt({ requestId: "", status: "saved" }),
    /Invalid scan receipt requestId/,
  );
  assert.throws(
    () => parseScanReceipt({ requestId: "req-1", status: "approved" }),
    /Invalid scan receipt status/,
  );
});
