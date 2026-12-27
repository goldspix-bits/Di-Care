import assert from "node:assert/strict";
import test from "node:test";
import type { Digest } from "../generated/client.ts";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { DigestOperations } from "./digest.ts";

const { mountDigests } = await import("./digest.ts");
const { money, share } = await import("./contract.ts");
const { linkedReport, reportHash } = await import("./link.ts");
const ID = "00000000-0000-0000-0000-00000000000a";

const entry = (id: string, changes = {}) => ({
  digest_id: id,
  week_start: "2026-12-14",
  revision: 1,
  reason: null,
  created_at: "2026-12-21T01:00:00Z",
  freshness: "fresh",
  superseded: false,
  ...changes,
});
const metric = (
  name: string,
  numerator: number | null,
  denominator: number | null,
) => ({ metric: name, numerator, denominator, unknown_reason: null });
function report(id: string, changes = {}, late: string[] = []): Digest {
  return {
    ...entry(id),
    content_hash: "hash",
    content: {
      freshness: "fresh",
      sources: ["roster", "billing"].map((kind) => ({
        kind,
        last_recorded_at: null,
        stale: late.includes(kind),
      })),
      queue: {
        as_of: "2026-12-21T01:00:00Z",
        missing_readings: [],
        held_loops: ["loop"],
        handover_tasks: { open: 2, past_due: 1 },
        follow_ups: { open: 0, past_due: 0 },
        unassigned_sessions: 3,
        stock_decisions: 0,
        expense_decisions: 0,
      },
      summary: {
        site_code: `SITE-${id}`,
        timezone: "Asia/Kolkata",
        opened_in_week: 1,
        outstanding: 1,
        past_due: 0,
        without_cost: 0,
        exposure: [{ currency: "INR", minor: "720000" }],
        cases: [
          {
            case_id: "case",
            count_id: "count",
            item_code: "DZ",
            lot_code: "LOT",
            base_unit: "each",
            delta: "-12.000000",
            exposure_minor: "720000",
            currency: "INR",
            reasons: ["quantity"],
            due_at: "2026-12-22T00:00:00Z",
          },
        ],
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
          run_id: `run-${id}`,
          week_start: "2026-12-14",
          week_end: "2026-12-20",
          week_complete: true,
          unresolved_sessions: 0,
          values: [
            metric("verified_coverage", 1, 2),
            metric("unverified_capture", null, null),
            metric("no_recorded_use", 0, 0),
          ],
        },
      },
    },
    ...changes,
  } as unknown as Digest;
}
const line = {
  lot_code: "LOT",
  base_unit: "each",
  expected: "140",
  observed: "128",
  delta: "-12",
  late_movements: 0,
  case_id: "case",
};

type Changes = Partial<Record<keyof DigestOperations, unknown>>;
function setup(changes: Changes = {}) {
  const links: (string | null)[] = [];
  const saved: string[] = [];
  const operations = {
    linked: null,
    link: (id: string | null) => links.push(id),
    listDigests: async () => ({ digests: [entry("A"), entry("B")] }),
    readDigest: async ({ digest_id }: { digest_id: string }) =>
      report(digest_id),
    readPdf: async () => "file",
    savePdf: (_: unknown, name: string) => saved.push(name),
    readSessions: async () => ({ sessions: [], next_cursor: null }),
    readCount: async () => ({
      lines: [line, { ...line, lot_code: "OTHER", case_id: null }],
    }),
    ...changes,
  } as unknown as DigestOperations;
  const { root, page } = createPage();
  const dispose = mountDigests(root, operations);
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
  return { page, at, click, dispose, links, saved };
}
function later<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((yes) => (resolve = yes));
  return { promise, resolve };
}

test("the newest report opens, and the address follows", async () => {
  const { page, at, click, links } = setup();
  await settle();
  assert.ok(at("report-open", "A"));
  assert.match(page.textContent, /1 of 2 \(50\.0%\)/);
  assert.match(page.textContent, /Unknown\. No roster/);
  assert.match(page.textContent, /No delivered sessions, so/);
  assert.match(page.textContent, /INR 7200\.00/);
  assert.match(page.textContent, /Expected INR 1500\.00\. Invoiced unknown/);
  assert.match(page.textContent, /Handover tasks: 2 open, 1 past due/);
  // No banner without a reason.
  for (const name of ["stale", "superseded", "incomplete", "unresolved"])
    assert.equal(at(name), null, name);
  await click("report", "B");
  assert.ok(at("report-open", "B"));
  assert.equal(at("report-open", "A"), null);
  assert.deepEqual(links, ["A", "B"]);
});

test("a linked report opens instead of the newest", async () => {
  const { at } = setup({ linked: "B" });
  await settle();
  assert.ok(at("report-open", "B"));
});

test("a link that is not for this person shows no report", async () => {
  const { page, at } = setup({
    linked: "X",
    listDigests: async () => ({ digests: [] }),
    readDigest: async () => {
      throw { status: 404, detail: { code: "not_found" } };
    },
  });
  await settle();
  assert.match(at("report-problem")!.textContent, /not in your inbox here/);
  assert.equal(at("pdf"), null);
  assert.doesNotMatch(page.textContent, /SITE-/);
});

test("stale sources and an unfinished week are said first", async () => {
  const shown = report("A", { reason: "late_scans", revision: 2 }, ["billing"]);
  Object.assign(shown.content.summary.run, {
    week_complete: false,
    unresolved_sessions: 4,
  });
  const { page, at } = setup({ readDigest: async () => shown });
  await settle();
  assert.match(at("stale")!.textContent, /^Out of date: Billing comparisons\./);
  assert.ok(at("incomplete"));
  assert.match(at("unresolved")!.textContent, /4/);
  assert.match(page.textContent, /Revision 2, late scans/);
});

test("a replaced revision leads to the newer one", async () => {
  const { at, click } = setup({
    linked: "A",
    listDigests: async () => ({
      digests: [entry("B", { revision: 2 }), entry("A", { superseded: true })],
    }),
    readDigest: async ({ digest_id }: { digest_id: string }) =>
      report(digest_id, { superseded: digest_id === "A" }),
  });
  await settle();
  assert.ok(at("superseded"));
  await click("newer", "B");
  assert.ok(at("report-open", "B"));
  assert.equal(at("superseded"), null);
});

test("a slow report never shows under another", async () => {
  const slow = later<Digest>();
  const { at, click } = setup({
    readDigest: ({ digest_id }: { digest_id: string }) =>
      digest_id === "A" ? slow.promise : Promise.resolve(report("B")),
  });
  await settle();
  await click("report", "B");
  slow.resolve(report("A"));
  await settle();
  assert.ok(at("report-open", "B"));
  assert.equal(at("report-open", "A"), null);
});

test("the last report is gone while the next one loads", async () => {
  const { page, click } = setup({
    readDigest: ({ digest_id }: { digest_id: string }) =>
      digest_id === "A" ? Promise.resolve(report("A")) : later().promise,
  });
  await settle();
  await click("report", "B");
  assert.doesNotMatch(page.textContent, /SITE-A/);
});

test("the sessions of a figure say which ones count", async () => {
  const asked: unknown[] = [];
  const session = (id: string, counted: boolean, captures: string[]) => ({
    source_booking_id: id,
    delivered_on: "2026-12-15",
    captures,
    counted,
  });
  const { page, at, click } = setup({
    readSessions: async (input: { cursor: string | null }) => {
      asked.push(input);
      return input.cursor
        ? { sessions: [session("S-2", false, [])], next_cursor: null }
        : { sessions: [session("S-1", true, ["barcode"])], next_cursor: "n" };
    },
  });
  await settle();
  assert.equal(at("explain", "metric/unverified_capture"), null);
  await click("explain", "metric/verified_coverage");
  assert.ok(at("session", "S-1/counted"));
  assert.ok(at("session", "S-2/other"));
  assert.deepEqual(asked[0], {
    run_id: "run-A",
    metric: "verified_coverage",
    cursor: null,
    limit: 100,
  });
  // The keyboard goes to the evidence, and back to where it was.
  assert.equal(page.ownerDocument.activeElement, at("evidence"));
  await click("close-evidence");
  assert.equal(at("evidence"), null);
  assert.equal(
    page.ownerDocument.activeElement,
    at("explain", "metric/verified_coverage"),
  );
});

test("a case shows its own count line only", async () => {
  const { at, click } = setup();
  await settle();
  await click("explain", "case/case");
  assert.match(at("line", "LOT")!.textContent, /said 140, counted 128/);
  assert.equal(at("line", "OTHER"), null);
  await click("report", "B");
  assert.equal(at("evidence"), null);
});

test("evidence that arrives late does not show under another report", async () => {
  const slow = later<unknown>();
  const { at, click } = setup({ readCount: () => slow.promise });
  await settle();
  await click("explain", "case/case");
  await click("report", "B");
  slow.resolve({ lines: [line] });
  await settle();
  assert.equal(at("evidence"), null);
});

for (const status of [401, 403, 404])
  test(`a refusal ${status} of the PDF or evidence removes the report`, async () => {
    const refuse = async () => {
      throw { status, detail: { code: status === 404 ? "not_found" : "" } };
    };
    for (const [name, value, operation] of [
      ["pdf", "A", "readPdf"],
      ["explain", "case/case", "readCount"],
      ["explain", "metric/verified_coverage", "readSessions"],
    ] as const) {
      const { page, at, click, saved } = setup({ [operation]: refuse });
      await settle();
      await click(name, value);
      assert.doesNotMatch(page.textContent, /SITE-|INR/);
      assert.equal(at("pdf"), null);
      assert.ok(at("report-problem"));
      assert.deepEqual(saved, []);
      // Without a session or the role, the inbox is closed as well.
      assert.equal(at("report") === null, status !== 404);
    }
  });

test("open evidence goes with its report", async () => {
  const { at, click } = setup({
    readPdf: async () => {
      throw { status: 403 };
    },
  });
  await settle();
  await click("explain", "case/case");
  assert.ok(at("line", "LOT"));
  await click("pdf", "A");
  assert.equal(at("evidence"), null);
  assert.equal(at("line"), null);
});

test("a slow inbox never replaces a newer one", async () => {
  const answers: ((value: unknown) => void)[] = [];
  const { at, click } = setup({
    linked: "A",
    listDigests: () => new Promise((yes) => answers.push(yes)),
  });
  await click("refresh");
  answers[1]!({ digests: [entry("B")] });
  await settle();
  answers[0]!({ digests: [entry("A")] });
  await settle();
  assert.ok(at("report", "B"));
  assert.equal(at("report", "A"), null);
});

test("a refused refresh leaves nothing", async () => {
  let refused = false;
  const { page, at, click } = setup({
    listDigests: async () => {
      if (refused) throw { status: 401 };
      return { digests: [entry("A")] };
    },
  });
  await settle();
  refused = true;
  await click("refresh");
  assert.equal(at("report"), null);
  assert.ok(at("list-problem"));
  assert.doesNotMatch(page.textContent, /SITE-/);
});

test("the PDF is saved once under its week and revision", async () => {
  let asked = 0;
  const file = later<unknown>();
  const { at, click, saved } = setup({
    readPdf: () => {
      asked += 1;
      return file.promise;
    },
  });
  await settle();
  await click("pdf", "A");
  assert.equal(at("pdf")!.disabled, true);
  await click("pdf", "A");
  file.resolve("file");
  await settle();
  assert.equal(asked, 1);
  assert.deepEqual(saved, ["monday-digest-2026-12-14-r1.pdf"]);
  assert.equal(at("pdf")!.disabled, false);
});

test("a PDF that arrives after the view closed or changed is not saved", async () => {
  for (const leave of ["close", "change"]) {
    const file = later<unknown>();
    const { click, saved, dispose } = setup({ readPdf: () => file.promise });
    await settle();
    await click("pdf", "A");
    if (leave === "close") dispose();
    else await click("report", "B");
    file.resolve("file");
    await settle();
    assert.deepEqual(saved, [], leave);
  }
});

test("only a whole report address is a link", () => {
  assert.equal(linkedReport(reportHash(ID)), ID);
  for (const hash of ["", "#report=", `#report=${ID}/pdf`, `#x&report=${ID}`])
    assert.equal(linkedReport(hash), null, hash);
  assert.equal(reportHash(null), "");
});

test("a share is rounded as in the document", () => {
  const rounded = (numerator: number, denominator: number) =>
    share({ metric: "verified_coverage", numerator, denominator } as never);
  assert.equal(rounded(1, 16), "1 of 16 (6.2%)");
  assert.equal(rounded(3, 16), "3 of 16 (18.8%)");
  assert.equal(rounded(2, 3), "2 of 3 (66.7%)");
  assert.equal(rounded(5, 5), "5 of 5 (100.0%)");
});

test("billing from other weeks is not shown as this week's", async () => {
  const { page } = setup();
  await settle();
  const text = page.textContent;
  const [week, any] = [
    text.indexOf("Billing for sessions in this week"),
    text.indexOf("Billing to review at that time, from any week"),
  ];
  assert.ok(week >= 0 && any > week);
  assert.ok(text.indexOf("Booking B-1, delivered 2026-11-20") > any);
});

test("figures are never guessed", () => {
  assert.equal(money(null, "INR"), "unknown");
  assert.equal(money(5, "INR"), "INR 0.05");
  assert.equal(money("100", "JPY"), "JPY 100 in its smallest unit");
  assert.equal(money("10.5", "INR"), "INR 10.5 in its smallest unit");
  const value = metric("verified_coverage", 0, 7) as never;
  assert.equal(share(value), "0 of 7 (0.0%)");
});
