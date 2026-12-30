import assert from "node:assert/strict";
import test from "node:test";
import "../testing/page.ts";

const { formatAmountOrUnknown, formatBillingError } = await import(
  "./contract.ts"
);

test("formatAmountOrUnknown never turns null into zero", () => {
  assert.equal(formatAmountOrUnknown(null, "INR"), "Unknown");
  assert.equal(formatAmountOrUnknown(250000, null), "Unknown");
  assert.equal(formatAmountOrUnknown(250000, "INR"), "2500.00 INR");
  assert.equal(formatAmountOrUnknown(0, "INR"), "0.00 INR");
  assert.equal(formatAmountOrUnknown(-5, "INR"), "-0.05 INR");
});

test("only a currency with hundredths gets two decimals", () => {
  assert.equal(
    formatAmountOrUnknown(250000, "JPY"),
    "250000 JPY in its smallest unit",
  );
  assert.equal(
    formatAmountOrUnknown(2 ** 53, "INR"),
    "INR amount too large to show exactly",
  );
});

test("formatBillingError maps billing 1.0.0 error codes", () => {
  for (const code of [
    "unknown_booking",
    "revision_conflict",
    "invoice_moved",
    "entity_required",
    "command_conflict",
  ]) {
    assert.equal(
      formatBillingError({
        status: 409,
        detail: {
          code,
          correlation_id: "00000000-0000-4000-8000-000000000099",
          retry: "never",
          fields: [],
        },
      }).retryable,
      "never",
    );
  }
  assert.equal(
    formatBillingError({ status: 403, detail: null }).retryable,
    "never",
  );
  assert.equal(formatBillingError(new Error("timeout")).retryable, "same_key");
});
