import assert from "node:assert/strict";
import test from "node:test";
import {
  formatCountError,
  formatLateMovementsBanner,
  formatMinorEstimate,
  isValidObservedQuantity,
} from "./contract.ts";

test("formatMinorEstimate formats exact minor strings without floating point", () => {
  assert.equal(
    formatMinorEstimate("720000", "INR"),
    "Estimated exposure: 7200.00 INR",
  );
  assert.equal(formatMinorEstimate("5", "INR"), "Estimated exposure: 0.05 INR");
  assert.equal(
    formatMinorEstimate("900719925474099312", "INR"),
    "Estimated exposure: 9007199254740993.12 INR",
  );
  assert.equal(
    formatMinorEstimate(null, null),
    "Estimated exposure: unknown (missing cost)",
  );
});

test("formatLateMovementsBanner only surfaces when lateMovements > 0", () => {
  assert.equal(formatLateMovementsBanner(0), null);
  assert.match(
    formatLateMovementsBanner(2) ?? "",
    /2 movements recorded after this count/,
  );
});

test("isValidObservedQuantity accepts 0 and exact decimal strings", () => {
  assert.equal(isValidObservedQuantity("0"), true);
  assert.equal(isValidObservedQuantity("128"), true);
  assert.equal(isValidObservedQuantity("12.5"), true);
  assert.equal(isValidObservedQuantity("-1"), false);
  assert.equal(isValidObservedQuantity("abc"), false);
});

test("formatCountError maps counts 1.0.0 codes and retry semantics", () => {
  assert.equal(
    formatCountError({
      status: 422,
      detail: {
        code: "currency_mismatch",
        correlation_id: "00000000-0000-4000-8000-000000000099",
        retry: "never",
        fields: ["lines[0]"],
      },
    }).retryable,
    "never",
  );
  assert.equal(
    formatCountError({
      status: 422,
      detail: {
        code: "invalid_cursor",
        correlation_id: "00000000-0000-4000-8000-000000000099",
        retry: "after_refresh",
        fields: [],
      },
    }).retryable,
    "refresh",
  );
  assert.equal(formatCountError(new Error("timeout")).retryable, "same_key");
});
