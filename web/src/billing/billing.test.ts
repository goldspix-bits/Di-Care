import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { BillingOperations, Review, ReviewDetail } from "./types.ts";

const { mountBilling } = await import("./billing.ts");

function review(id: string, changes: Partial<Review> = {}): Review {
  return {
    session_id: id,
    source_booking_id: `BOOK-${id}`,
    booked_service: "HD",
    payer_code: "PAYER",
    booked_date: "2026-12-01",
    delivered_on: "2026-12-01",
    ownership: "FIRST",
    revision: 1,
    state: "mismatch",
    reasons: ["invoice_amount"],
    notes: [],
    due_on: "2026-12-08",
    expected_code: "HD-FIRST",
    expected_amount_minor: 250000,
    expected_currency: "INR",
    rate_revision: "rate",
    invoice: invoice(1, 240000),
    compared_at: "2026-12-02T08:00:00Z",
    ...changes,
  } as Review;
}

function invoice(revision: number, amount: number | null) {
  return {
    source: "billing",
    line_ref: "L-1",
    revision,
    service_date: "2026-12-01",
    code: "HD-FIRST",
    ownership: "FIRST",
    amount_minor: amount,
    currency: amount === null ? null : "INR",
  } as unknown as NonNullable<Review["invoice"]>;
}

function detail(found: Review, invoices = [invoice(1, 240000)]): ReviewDetail {
  return {
    review: found,
    invoices,
    history: invoices.map((_, n) => ({
      revision: n + 1,
      state: n ? "matched" : "mismatch",
      reasons: n ? [] : ["invoice_amount"],
      compared_at: "2026-12-02T08:00:00Z",
    })),
  } as unknown as ReviewDetail;
}

function later<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((yes, no) => ((resolve = yes), (reject = no)));
  return { promise, resolve, reject };
}

type Changes = Partial<Record<keyof BillingOperations, unknown>>;
function setup(changes: Changes = {}) {
  let keys = 0;
  const operations = {
    canCompare: true,
    initialServiceDate: "2026-12-01",
    createIdempotencyKey: () => `key-${++keys}`,
    now: () => "2026-12-02T08:00:00Z",
    readBillingReviews: async () => ({
      counts: { mismatch: 2 },
      reviews: [review("A"), review("B")],
      next_cursor: null,
    }),
    readBillingReview: async ({ session_id }: { session_id: string }) =>
      detail(review(session_id)),
    compareDay: async () => ({}),
    ...changes,
  } as unknown as BillingOperations;
  const { root, page } = createPage();
  const dispose = mountBilling(root, operations);
  const at = (name: string, value?: string): FakeElement | null =>
    page.querySelector(
      value === undefined ? `[data-${name}]` : `[data-${name}="${value}"]`,
    );
  const click = async (name: string, value?: string) => {
    const node = at(name, value);
    assert.ok(node, `${name} ${value ?? ""}`);
    node.click();
    await settle();
  };
  return { page, at, click, dispose };
}

test("the last opened booking stays open when an earlier answer is slow", async () => {
  const slow = later<ReviewDetail>();
  const { at, click } = setup({
    readBillingReview: ({ session_id }: { session_id: string }) =>
      session_id === "A"
        ? slow.promise
        : Promise.resolve(detail(review(session_id))),
  });
  await settle();
  await click("review-session-id", "A");
  await click("review-session-id", "B");
  slow.resolve(detail(review("A")));
  await settle();
  assert.match(at("billing-drawer")!.textContent, /BOOK-B/);
  assert.doesNotMatch(at("billing-drawer")!.textContent, /BOOK-A/);
});

test("a booking that cannot be opened shows no other booking", async () => {
  const { at, click } = setup({
    readBillingReview: async ({ session_id }: { session_id: string }) => {
      if (session_id === "B")
        throw { status: 404, detail: { code: "not_found" } };
      return detail(review(session_id));
    },
  });
  await settle();
  await click("review-session-id", "A");
  await click("review-session-id", "B");
  assert.doesNotMatch(at("billing-drawer")!.textContent, /BOOK-A/);
  assert.ok(at("billing-error"));
});

test("rows of one filter never show under another", async () => {
  let fail = false;
  const { page, at } = setup({
    readBillingReviews: async () => {
      if (fail) throw new Error("offline");
      return {
        counts: { mismatch: 1 },
        reviews: [review("A")],
        next_cursor: null,
      };
    },
  });
  assert.match(page.textContent, /Loading/);
  assert.doesNotMatch(page.textContent, /Nothing matches/);
  await settle();
  fail = true;
  const filter = at("billing-filter")!;
  filter.value = "matched";
  filter.dispatchEvent({ type: "change" });
  await settle();
  assert.equal(at("review-session-id"), null);
  assert.equal(at("billing-count"), null);
  assert.ok(at("billing-error"));
  assert.doesNotMatch(page.textContent, /Nothing matches/);
});

test("a lost answer is asked for again with the same request", async () => {
  const sent: unknown[] = [];
  const { page, at, click } = setup({
    compareDay: async (input: unknown) => {
      sent.push(input);
      if (sent.length === 1) throw new Error("connection lost");
    },
  });
  await settle();
  await click("billing-compare");
  assert.match(at("billing-compare")!.textContent, /Try again/);
  await click("billing-compare");
  assert.equal(sent.length, 2);
  assert.deepEqual(sent[0], sent[1]);
  assert.match(page.textContent, /Compared the bookings of 2026-12-01/);
  await click("billing-compare");
  assert.notDeepEqual(sent[2], sent[0]);
});

test("another day is another request", async () => {
  const sent: { key: string; service_date: string }[] = [];
  const { at, click } = setup({
    compareDay: async (input: { key: string; service_date: string }) => {
      sent.push(input);
      throw new Error("connection lost");
    },
  });
  await settle();
  await click("billing-compare");
  const date = at("billing-date")!;
  date.value = "2026-11-30";
  date.dispatchEvent({ type: "change" });
  await settle();
  await click("billing-compare");
  assert.deepEqual(
    sent.map((s) => [s.key, s.service_date]),
    [
      ["key-1", "2026-12-01"],
      ["key-2", "2026-11-30"],
    ],
  );
});

test("a corrected line shows both revisions and the new result", async () => {
  let corrected = false;
  const { at, click } = setup({
    readBillingReviews: async () => ({
      counts: {},
      reviews: corrected ? [] : [review("A")],
      next_cursor: null,
    }),
    readBillingReview: async () =>
      corrected
        ? detail(
            review("A", {
              state: "matched",
              reasons: [],
              revision: 2,
              invoice: invoice(2, 250000),
            }),
            [invoice(1, 240000), invoice(2, 250000)],
          )
        : detail(review("A")),
  });
  await settle();
  await click("review-session-id", "A");
  const drawer = () => at("billing-drawer")!.textContent;
  assert.match(drawer(), /2500\.00 INR/);
  assert.match(drawer(), /-100\.00 INR/);
  assert.match(drawer(), /not money that was lost or recovered/);
  assert.ok(at("review-reason", "invoice_amount"));
  corrected = true;
  await click("billing-refresh");
  assert.ok(at("invoice-line", "billing/L-1/1/replaced"));
  assert.ok(at("invoice-line", "billing/L-1/2/current"));
  assert.ok(at("review-state", "matched"));
  assert.equal(at("review-reason"), null);
  // The earlier result keeps its reason.
  assert.match(drawer(), /Differs · The invoiced amount differs/);
});

test("nothing old is shown while the next answer is on its way", async () => {
  const detailAnswer = later<ReviewDetail>();
  const listAnswer = later<never>();
  let filtered = false;
  const { page, at, click } = setup({
    readBillingReview: ({ session_id }: { session_id: string }) =>
      session_id === "A"
        ? Promise.resolve(detail(review("A")))
        : detailAnswer.promise,
    readBillingReviews: () =>
      filtered
        ? listAnswer.promise
        : Promise.resolve({
            counts: { mismatch: 2 },
            reviews: [review("A"), review("B")],
            next_cursor: null,
          }),
  });
  await settle();
  await click("review-session-id", "A");
  await click("review-session-id", "B");
  assert.doesNotMatch(at("billing-drawer")!.textContent, /BOOK-A/);
  filtered = true;
  const filter = at("billing-filter")!;
  filter.value = "matched";
  filter.dispatchEvent({ type: "change" });
  await settle();
  assert.equal(at("review-session-id"), null);
  assert.match(page.textContent, /Loading/);
});

test("a refresh that fails leaves nothing that may be out of date", async () => {
  let fail = false;
  const answer = <T>(value: T): Promise<T> =>
    fail ? Promise.reject(new Error("offline")) : Promise.resolve(value);
  const { at, click } = setup({
    readBillingReviews: () =>
      answer({ counts: {}, reviews: [review("A")], next_cursor: null }),
    readBillingReview: () => answer(detail(review("A"))),
  });
  await settle();
  await click("review-session-id", "A");
  assert.ok(at("review-state", "mismatch"));
  fail = true;
  await click("billing-refresh");
  assert.equal(at("review-session-id"), null);
  assert.equal(at("review-state"), null);
});

test("an unknown amount is never a zero or a difference", async () => {
  const known = { ...invoice(1, 240000), currency: "INR" };
  const unknown = { ...known, amount_minor: null };
  for (const [found, wording] of [
    [review("A", { invoice: unknown }), /Invoiced amountUnknown/],
    [review("A", { expected_amount_minor: null }), /Expected amountUnknown/],
    [review("A", { expected_currency: "USD" }), /2500\.00 USD/],
    [review("A", { expected_amount_minor: 240000 }), /2400\.00 INR/],
  ] as const) {
    const { at, click } = setup({
      readBillingReview: async () => detail(found),
    });
    await settle();
    await click("review-session-id", "A");
    assert.match(at("billing-drawer")!.textContent, wording);
    assert.equal(at("billing-difference"), null);
  }
});

test("without the right to compare there is nothing to press", async () => {
  const { at } = setup({ canCompare: false });
  await settle();
  assert.equal(at("billing-compare"), null);
  assert.equal(at("billing-date"), null);
});

test("a closed view ignores answers that come later", async () => {
  const slow = later<ReviewDetail>();
  const { page, click, dispose } = setup({
    readBillingReview: () => slow.promise,
  });
  await settle();
  await click("review-session-id", "A");
  dispose();
  slow.resolve(detail(review("A")));
  await settle();
  assert.equal(page.textContent, "");
});

test("two invoices are never called none", async () => {
  const both = review("A", { invoice: null, reasons: ["multiple_invoices"] });
  const { at, click } = setup({
    readBillingReviews: async () => ({
      counts: { unavailable: 1 },
      reviews: [both],
      next_cursor: null,
    }),
    readBillingReview: async () => detail(both),
  });
  await settle();
  await click("review-session-id", "A");
  for (const part of ["review-session-id", "billing-drawer"]) {
    assert.match(at(part)!.textContent, /Several invoices/);
    assert.doesNotMatch(at(part)!.textContent, /No invoice/);
  }
});

test("a session that still runs is not called undelivered", async () => {
  const { at, click } = setup({
    readBillingReview: async () =>
      detail(review("A", { delivered_on: null, reasons: ["not_finished"] })),
  });
  await settle();
  await click("review-session-id", "A");
  assert.match(at("billing-drawer")!.textContent, /Not finished yet/);
  assert.doesNotMatch(at("billing-drawer")!.textContent, /Not delivered/);
});

test("a refresh shows the queue and the booking of one moment", async () => {
  const list = later<unknown>();
  let again = false;
  const fixed = review("A", {
    state: "matched",
    reasons: [],
    invoice: invoice(2, 250000),
  });
  const page = (found: Review) => ({
    counts: {},
    reviews: [found],
    next_cursor: null,
  });
  const { at, click } = setup({
    readBillingReviews: () =>
      again ? list.promise : Promise.resolve(page(review("A"))),
    readBillingReview: async () => detail(again ? fixed : review("A")),
  });
  await settle();
  await click("review-session-id", "A");
  again = true;
  await click("billing-refresh");
  // The booking has its answer, but the queue has not.
  assert.ok(at("review-state", "mismatch"));
  assert.match(at("billing-reading")!.textContent, /from before/);
  list.resolve(page(fixed));
  await settle();
  assert.ok(at("review-state", "matched"));
  assert.match(at("review-session-id", "A")!.textContent, /Agrees/);
  assert.equal(at("billing-reading"), null);
});

test("two results of one booking are never shown beside each other", async () => {
  const old = review("A");
  const fixed = review("A", { state: "matched", reasons: [], revision: 9 });
  const { at, click } = setup({
    readBillingReviews: async () => ({
      counts: {},
      reviews: [old],
      next_cursor: null,
    }),
    readBillingReview: async () => detail(fixed),
  });
  await settle();
  await click("review-session-id", "A");
  await click("billing-refresh");
  assert.equal(at("review-state", "matched"), null);
  assert.match(at("billing-drawer")!.textContent, /changed while/);
});

test("an amount that this browser cannot hold gives no difference", async () => {
  const { at, click } = setup({
    readBillingReview: async () =>
      detail(
        review("A", {
          expected_amount_minor: 2 ** 53,
          invoice: invoice(1, 2 ** 53 + 2),
        }),
      ),
  });
  await settle();
  await click("review-session-id", "A");
  assert.match(at("billing-drawer")!.textContent, /too large to show exactly/);
  assert.equal(at("billing-difference"), null);
});

test("a repeated read never shows two results meanwhile", async () => {
  const slow = later<unknown>();
  let lists = 0;
  const old = { counts: {}, reviews: [review("A")], next_cursor: null };
  const { at, click } = setup({
    readBillingReviews: () =>
      ++lists < 3 ? Promise.resolve(old) : slow.promise,
    readBillingReview: async () =>
      detail(
        lists < 2
          ? review("A")
          : review("A", { state: "matched", reasons: [], revision: 9 }),
      ),
  });
  await settle();
  await click("review-session-id", "A");
  await click("billing-refresh");
  assert.equal(lists, 3);
  // Both are still those of the last moment that fitted.
  assert.equal(at("review-state", "matched"), null);
  assert.ok(at("review-state", "mismatch"));
});

test("a booking that left the queue keeps no old difference open", async () => {
  let lists = 0;
  let details = 0;
  const { at, click } = setup({
    readBillingReviews: async () => ({
      counts: {},
      reviews: ++lists < 2 ? [review("A")] : [],
      next_cursor: null,
    }),
    // The correction is saved just after this booking was read again.
    readBillingReview: async () =>
      detail(
        ++details < 3
          ? review("A")
          : review("A", { state: "matched", reasons: [], revision: 9 }),
      ),
  });
  await settle();
  await click("review-session-id", "A");
  await click("billing-refresh");
  assert.equal(details, 3);
  assert.equal(at("review-state", "mismatch"), null);
});

test("opening a booking never shows it beside its older result", async () => {
  const slow = later<unknown>();
  let lists = 0;
  const { at, click } = setup({
    readBillingReviews: () =>
      ++lists === 1
        ? Promise.resolve({
            counts: {},
            reviews: [review("A")],
            next_cursor: null,
          })
        : slow.promise,
    readBillingReview: async () =>
      detail(review("A", { state: "unavailable", revision: 9 })),
  });
  await settle();
  await click("review-session-id", "A");
  assert.equal(lists, 2);
  assert.equal(at("review-state", "unavailable"), null);
});

test("a day that ends between two reads is read again", async () => {
  let lists = 0;
  const { at, click } = setup({
    readBillingReviews: async () => ({
      counts: {},
      reviews: [review("A", { state: ++lists < 2 ? "pending" : "overdue" })],
      next_cursor: null,
    }),
    readBillingReview: async () => detail(review("A", { state: "overdue" })),
  });
  await settle();
  await click("review-session-id", "A");
  assert.equal(lists, 2);
  assert.equal(at("review-state", "pending"), null);
});

test("pages from two moments are read again", async () => {
  let reads = 0;
  const { page } = setup({
    readBillingReviews: async ({ cursor }: { cursor: string | null }) => {
      reads++;
      // A was corrected after the first page.
      if (reads === 1)
        return {
          counts: { mismatch: 2 },
          reviews: [review("A")],
          next_cursor: "next",
        };
      return cursor || reads > 3
        ? {
            counts: { mismatch: 1, matched: 1 },
            reviews: [review("B")],
            next_cursor: null,
          }
        : {
            counts: { mismatch: 1, matched: 1 },
            reviews: [],
            next_cursor: "next",
          };
    },
  });
  await settle();
  assert.equal(reads, 4);
  assert.doesNotMatch(page.textContent, /BOOK-A/);
  assert.match(page.textContent, /BOOK-B/);
});

test("an undelivered booking with several invoices does not say there is none", async () => {
  const { page } = setup({
    readBillingReviews: async () => ({
      counts: {},
      reviews: [review("A", { invoice: null, reasons: ["not_delivered"] })],
      next_cursor: null,
    }),
  });
  await settle();
  assert.match(page.textContent, /Several invoices/);
});
