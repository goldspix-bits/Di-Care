import assert from "node:assert/strict";
import test from "node:test";
import type { Digest } from "../generated/client.ts";
import { createPage, settle } from "../testing/page.ts";
import type { DigestOperations } from "./digest.ts";

const { mountDigests } = await import("./digest.ts");
const { share } = await import("./contract.ts");

const ENTRY = {
  digest_id: "A",
  week_start: "2026-12-14",
  revision: 1,
  reason: null,
  created_at: "2026-12-21T01:00:00Z",
  freshness: "fresh",
  superseded: false,
};
const REPORT = {
  ...ENTRY,
  content_hash: "hash",
  content: {
    freshness: "fresh",
    sources: [],
    queue: {
      as_of: "2026-12-21T01:00:00Z",
      missing_readings: [],
      held_loops: [],
      handover_tasks: { open: 0, past_due: 0 },
      follow_ups: { open: 0, past_due: 0 },
      unassigned_sessions: 0,
      stock_decisions: 0,
      expense_decisions: 0,
    },
    summary: {
      site_code: "SITE",
      timezone: "Asia/Kolkata",
      opened_in_week: 0,
      outstanding: 0,
      past_due: 0,
      without_cost: 0,
      exposure: [],
      cases: [],
      billing: {
        week: {
          matched: 1,
          pending: 0,
          overdue: 0,
          mismatch: 1,
          unavailable: 0,
        },
        not_compared: 0,
        outstanding: 1,
        last_compared: "2026-12-20T00:00:00Z",
        items: [
          {
            source_booking_id: "B-1",
            booked_date: "2026-11-19",
            delivered_on: "2026-11-20",
            state: "mismatch",
            reasons: ["invoice_amount"],
            due_on: null,
            expected_amount_minor: 150000,
            expected_currency: "INR",
            invoiced_amount_minor: null,
            invoiced_currency: null,
          },
        ],
      },
      run: {
        run_id: "run",
        week_start: "2026-12-14",
        week_end: "2026-12-20",
        week_complete: true,
        unresolved_sessions: 0,
        values: [],
      },
    },
  },
} as unknown as Digest;

test("a share is rounded as in the document", () => {
  const rounded = (numerator: number, denominator: number) =>
    share({ metric: "verified_coverage", numerator, denominator } as never);
  assert.equal(rounded(1, 16), "1 of 16 (6.2%)");
  assert.equal(rounded(3, 16), "3 of 16 (18.8%)");
  assert.equal(rounded(2, 3), "2 of 3 (66.7%)");
  assert.equal(rounded(5, 5), "5 of 5 (100.0%)");
});

test("billing from other weeks is not shown as this week's", async () => {
  const { root, page } = createPage();
  mountDigests(root, {
    linked: null,
    link: () => {},
    listDigests: async () => ({ digests: [ENTRY] }),
    readDigest: async () => REPORT,
  } as unknown as DigestOperations);
  await settle();
  const text = page.textContent;
  const [week, any] = [
    text.indexOf("Billing for sessions in this week"),
    text.indexOf("Billing to review at that time, from any week"),
  ];
  assert.ok(week >= 0 && any > week);
  assert.ok(text.indexOf("Booking B-1, delivered 2026-11-20") > any);
});
