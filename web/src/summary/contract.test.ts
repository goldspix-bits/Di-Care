import assert from "node:assert/strict";
import test from "node:test";
import {
  formatAmountOrUnknown,
  formatMetricValue,
  formatMinorEstimate,
  formatSummaryError,
} from "./contract.ts";

test("formatMetricValue never renders null or zero denominator as 0%", () => {
  assert.equal(
    formatMetricValue({
      metric: "verified_coverage",
      numerator: null,
      denominator: null,
      unknown_reason: "no_roster",
    }),
    "Unknown (no_roster)",
  );
  assert.equal(
    formatMetricValue({
      metric: "verified_coverage",
      numerator: 0,
      denominator: 0,
      unknown_reason: "no_eligible_sessions",
    }),
    "Unknown (no_eligible_sessions)",
  );
  assert.equal(
    formatMetricValue({
      metric: "verified_coverage",
      numerator: 5,
      denominator: 6,
      unknown_reason: null,
    }),
    "5 / 6",
  );
});

test("formatMinorEstimate formats exact minor strings as estimates", () => {
  assert.equal(formatMinorEstimate("720000", "INR"), "7200.00 INR (estimate)");
  assert.equal(formatMinorEstimate(null, null), "Unknown (no cost)");
});

test("formatAmountOrUnknown never turns null into zero", () => {
  assert.equal(formatAmountOrUnknown(null, "INR"), "Unknown");
  assert.equal(formatAmountOrUnknown(250000, "INR"), "2500.00 INR");
});

test("formatSummaryError maps HTTP auth and scope errors", () => {
  assert.match(formatSummaryError({ status: 401 }), /sign in/);
  assert.match(formatSummaryError({ status: 403 }), /manager role/);
  assert.match(formatSummaryError({ status: 404 }), /not found/);
  assert.match(formatSummaryError({ status: 503 }), /unavailable/);
});
