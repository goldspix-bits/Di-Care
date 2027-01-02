import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { SchemeOperations } from "./scheme.ts";

const { mountScheme } = await import("./scheme.ts");
const AT = "2026-12-24T12:00:00.000Z";
const file = {
  import_id: "i-1",
  source: "portal",
  checksum: "c",
  outcome: "imported",
  reason: null,
  line: null,
  row_count: 2,
  period_from: "2026-11-01",
  period_to: "2026-11-30",
  dataset_id: null,
  uploaded_by: "me",
  uploaded_at: AT,
};
const bad = {
  ...file,
  import_id: "i-2",
  outcome: "rejected",
  reason: "wrong_entity",
  line: 2,
};
async function setup(more: Record<string, unknown> = {}) {
  const { page, root } = createPage();
  const sent: unknown[] = [];
  mountScheme(root, {
    me: "me",
    can: () => true,
    now: () => Date.parse(AT),
    createIdempotencyKey: () => "key",
    read: async () => ({
      accepts: {
        source: "portal",
        scheme: "PM-JAY",
        state: "KA",
        entity_ref: "HOSP-1",
      },
      columns: ["scheme", "state"],
      files: [bad, file],
    }),
    open: async () => ({
      file,
      rows: [
        {
          line: 2,
          claim_ref: "CLM-1",
          service_date: "2026-11-03",
          package_code: "HD-01",
          amount_minor: null,
          official_status: "Under process",
          status_at: AT,
        },
      ],
    }),
    send: async (input: unknown) => {
      sent.push(input);
      return { file: bad };
    },
    ...more,
  } as unknown as SchemeOperations);
  await settle();
  const at = (selector: string) => page.querySelector(selector) as FakeElement;
  return { page, at, sent };
}

test("a file is sent as it is, and a bad one says which line is wrong", async () => {
  const { page, at, sent } = await setup();
  assert.match(
    page.textContent,
    /Only files from portal for PM-JAY, KA, HOSP-1/,
  );
  const chooser = at("[data-field-scheme]") as unknown as {
    files: unknown[];
    dispatchEvent: (event: unknown) => void;
  };
  chooser.files = [{ text: async () => "a,b" }];
  chooser.dispatchEvent({ type: "change" });
  await settle();
  assert.deepEqual(sent, [{ key: "key", occurred_at: AT, body: "a,b" }]);
  assert.match(
    page.textContent,
    /Not taken. It belongs to another billing entity. Look at line 2./,
  );
});

test("rows show the status and time of the source, and no guess", async () => {
  const { page, at } = await setup();
  assert.ok(at('[data-file="rejected/wrong_entity"]'));
  at("[data-open]").click();
  await settle();
  assert.match(
    page.textContent,
    /CLM-1, 2026-11-03, HD-01, no amount given: "Under process" on/,
  );
});

test("somebody who is not named is told so", async () => {
  const { page, at } = await setup({
    read: () => Promise.reject({ code: "not_a_scheme_officer" }),
  });
  assert.match(page.textContent, /Only the named scheme officer/);
  assert.equal(at("[data-field-scheme]"), null);
});

test("who is not the scheme officer hears why there is no list", async () => {
  const page = await setup({
    read: async () => {
      throw { status: 403, detail: { code: "not_a_scheme_officer" } };
    },
  });
  assert.match(
    page.page.textContent,
    /Only the named scheme officer sees these files/,
  );
});
