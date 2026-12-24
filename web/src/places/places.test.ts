import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { PlacesOperations } from "./places.ts";

const { mountPlaces } = await import("./places.ts");
const { dress, readableUnderWhite } = await import("./look.ts");
const AT = "2026-12-24T08:00:00.000Z";
const version = (revision: number, more: object = {}) => ({
  revision,
  place_name: `Centre ${revision}`,
  brand_name: "Synthetic Care",
  colour: "#123456",
  logo: null,
  restored_from: null,
  changed_by: "me",
  changed_at: AT,
  ...more,
});
const request = (place_name: string, requested_by: string) => ({
  request_id: `id-${place_name}`,
  place_name,
  site_code: "SOUTH",
  region_code: "R1",
  timezone: "Asia/Kolkata",
  entity: "new" as const,
  entity_code: "E2",
  reason: "second_centre",
  requested_by,
  requested_at: AT,
});
const view = {
  revisions: [version(2, { colour: "#654321" }), version(1)],
  requests: [request("South", "boss"), request("East", "me")],
};

async function setup(changes: Partial<PlacesOperations> = {}) {
  const page = createPage();
  const sent: [string, unknown][] = [];
  const keep = (name: string) => async (input: unknown) =>
    void sent.push([name, input]);
  let keys = 0;
  mountPlaces(page.root as unknown as HTMLElement, {
    me: "me",
    now: () => Date.parse(AT),
    createIdempotencyKey: () => `key-${++keys}`,
    confirm: async (action, object_ref) => {
      sent.push(["confirm", `${action} ${object_ref}`]);
      return "proof-1";
    },
    readPlace: async () => view,
    change: keep("change"),
    restore: keep("restore"),
    requestPlace: keep("ask"),
    decidePlace: keep("decide"),
    wear: (look) => void sent.push(["wear", look.colour]),
    ...changes,
  });
  await settle();
  const at = (selector: string) =>
    (page.root as unknown as FakeElement).querySelector(
      selector,
    ) as FakeElement | null;
  const click = async (selector: string) => {
    at(selector)!.click();
    await settle();
  };
  const fill = (name: string, value: string, event = "input") => {
    const node = at(`[data-field-${name}]`)!;
    node.value = value;
    node.dispatchEvent(new Event(event));
  };
  const text = () => (page.root as unknown as FakeElement).textContent ?? "";
  return { at, click, fill, text, sent };
}

test("white text needs a dark enough colour", () => {
  assert.equal(readableUnderWhite("#103d39"), true);
  assert.equal(readableUnderWhite("#767676"), true);
  assert.equal(readableUnderWhite("#777777"), false);
  assert.equal(readableUnderWhite("red"), false);
});

test("a header shows only a checked colour and picture", () => {
  const { root } = createPage();
  const header = root as unknown as HTMLElement;
  dress(header, { brand_name: "A <b>", colour: "red;x", logo: '"><script>' });
  assert.equal(header.getAttribute("style"), null);
  assert.equal(header.querySelector("img"), null);
  assert.equal(header.textContent, "A <b>");
  dress(header, { brand_name: "A", colour: "#123456", logo: "aGk=" });
  assert.match(header.getAttribute("style") ?? "", /#123456/);
  assert.ok(header.querySelector("img"));
});

test("a change is previewed, checked and saved on what was seen", async () => {
  const page = await setup();
  await page.click("[data-edit]");
  page.fill("place-name", " North ");
  page.fill("colour", "#FFEE00");
  page.fill("colour", "#FFEE00", "change");
  assert.ok(page.at('[data-preview="#ffee00"]'));
  await page.click("[data-save-look]");
  assert.match(page.text(), /Choose a darker one/);
  assert.equal(page.sent.length, 0);
  page.fill("colour", "#aa0000");
  await page.click("[data-save-look]");
  assert.deepEqual(page.sent, [
    [
      "change",
      {
        key: "key-1",
        body: {
          changed_at: AT,
          base_revision: 2,
          look: {
            place_name: "North",
            brand_name: "Synthetic Care",
            colour: "#aa0000",
            logo: null,
          },
        },
      },
    ],
    ["wear", "#aa0000"],
  ]);
});

test("an earlier version is used again as a new one", async () => {
  const page = await setup();
  assert.equal(page.at('[data-restore="2"]'), null);
  await page.click('[data-restore="1"]');
  assert.deepEqual(page.sent, [
    [
      "restore",
      {
        key: "key-1",
        body: { changed_at: AT, base_revision: 2, revision: 1 },
      },
    ],
    ["wear", "#123456"],
  ]);
  assert.match(page.text(), /Version 1 is used again/);
});

test("a change by somebody else is never overwritten unseen", async () => {
  const page = await setup({
    change: async () => {
      throw { status: 409, detail: { code: "settings_changed" } };
    },
  });
  await page.click("[data-edit]");
  await page.click("[data-save-look]");
  assert.match(page.text(), /Somebody else saved a change/);
});

test("a new place needs its codes", async () => {
  const page = await setup();
  page.fill("new-name", "South Centre");
  page.fill("place-reason", "Second centre");
  page.fill("site-code", "has space");
  page.fill("region-code", "R1");
  page.fill("entity-code", "E2");
  page.fill("timezone", "Asia/Kolkata");
  await page.click("[data-ask-place]");
  assert.match(page.text(), /without spaces/);
  page.fill("site-code", "SOUTH");
  await page.click("[data-ask-place]");
  const body = {
    requested_at: AT,
    place_name: "South Centre",
    site: { code: "SOUTH", region_code: "R1", timezone: "Asia/Kolkata" },
    entity: "new",
    entity_code: "E2",
    reason: "second_centre",
  };
  assert.deepEqual(page.sent, [["ask", { key: "key-1", body }]]);

  page.fill("where", "here", "change");
  assert.equal(page.at("[data-field-site-code]"), null);
  page.fill("new-name", "Partner");
  page.fill("entity-code", "P1");
  page.fill("place-reason", "Partner");
  await page.click("[data-ask-place]");
  assert.deepEqual(page.sent[1], [
    "ask",
    {
      key: "key-2",
      body: {
        ...body,
        place_name: "Partner",
        site: null,
        entity_code: "P1",
        reason: "partner",
      },
    },
  ]);
});

test("somebody else approves a place, with the second factor", async () => {
  const page = await setup();
  assert.equal(page.at('[data-place-approve="East"]'), null);
  page.fill("place-decision", "Checked");
  await page.click('[data-place-approve="South"]');
  assert.deepEqual(page.sent, [
    ["confirm", "access.decide place/id-South"],
    [
      "decide",
      {
        request_id: "id-South",
        key: "key-1",
        body: {
          decided_at: AT,
          verdict: "approve",
          reason: "checked",
          proof_id: "proof-1",
        },
      },
    ],
  ]);
  assert.match(page.text(), /South is made/);
});

test("a new place without a name offers to choose one", async () => {
  const { at, click, text } = await setup({
    readPlace: async () => ({ revisions: [], requests: [] }),
  });
  assert.match(text(), /This place has no name yet/);
  await click("[data-edit]");
  assert.ok(at("[data-field-place-name]"));
});
