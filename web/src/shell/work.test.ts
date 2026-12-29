import assert from "node:assert/strict";
import test from "node:test";
import { createPage } from "../testing/page.ts";

const { createWork } = await import("./work.ts");
const { toCode } = await import("./words.ts");

test("a field shows how its text will be saved, before it is", () => {
  const { root, page } = createPage();
  const work = createWork(root, {
    render: () => {},
    look: async () => {},
    refusals: {},
    me: "me",
  });
  work.add("card");
  work.part("card", null, (card) => {
    card.appendChild(
      work.input("Outcome", "outcome", "", () => {}, { code: true }),
    );
  });
  const field = page.querySelector("[data-field-outcome]")!;
  const shown = () => page.querySelector("[data-saved-as]")!.textContent;
  const type = (value: string) => {
    field.value = value;
    field.dispatchEvent({ type: "input" });
  };
  type("Family called");
  assert.equal(shown(), "");
  type("K+ 6.5, call Dr. Rao");
  assert.equal(shown(), "Saved as: K 6 5 call dr rao");
  type("रोगी");
  assert.match(shown(), /letters a to z/);
  // A pasted text stays whole, and says that it is too long to be saved.
  assert.ok(!((field as unknown as { maxLength?: number }).maxLength! > 0));
  type("safe to use only after inspection ".repeat(3));
  assert.match(shown(), /Too long/);
  type("a".repeat(65));
  assert.match(shown(), /Remove 1 character/);
  type("9".repeat(64));
  assert.match(shown(), /Remove 3 characters/);
});

test("a text that is too long is never cut in silence", () => {
  assert.equal(toCode("a".repeat(64)).length, 64);
  assert.equal(toCode("a".repeat(65)), "");
});

test("a session that ended meanwhile keeps the request, because it may be saved", async () => {
  const { root, page } = createPage();
  const keys: string[] = [];
  const draw = () =>
    work.part("card", null, (card) => work.result(card, "card"));
  const work = createWork(root, {
    render: draw,
    look: async () => {},
    refusals: {},
    me: "me",
  });
  work.add("card");
  await work.submit("card", async (key) => {
    keys.push(key);
    throw { status: 401, detail: { code: "login_required" } };
  });
  assert.match(page.textContent, /session ended.*may be saved/);
  page.querySelector("[data-retry]")!.click();
  await new Promise((resolve) => setTimeout(resolve));
  assert.equal(keys.length, 2);
  assert.equal(keys[0], keys[1]);
});

test("a repeat that is refused before its turn does not settle the first one", async () => {
  const { root, page } = createPage();
  const work = createWork(root, {
    render: () => work.part("card", null, (card) => work.result(card, "card")),
    look: async () => {},
    refusals: {},
    me: "me",
  });
  work.add("card");
  const errors: unknown[] = [
    new Error("Connection lost"),
    { status: 429, detail: null },
    { status: 409, detail: { code: "stale_version" } },
    { status: 429, detail: null },
  ];
  const keys: string[] = [];
  const run = async (key: string): Promise<string> => {
    keys.push(key);
    throw errors.shift();
  };
  await work.submit("card", run);
  for (let n = 0; n < 2; n++) {
    page.querySelector("[data-retry]")!.click();
    await new Promise((resolve) => setTimeout(resolve));
  }
  assert.equal(new Set(keys).size, 1);
  // That one was judged, so the next request is a new one. A first refusal is final.
  await work.submit("card", run);
  assert.equal(new Set(keys).size, 2);
  assert.equal(page.querySelector("[data-retry]"), null);
});

test("a choice that is no longer offered is not shown as empty", () => {
  const { root, page } = createPage();
  const work = createWork(root, {
    render: () => {},
    look: async () => {},
    refusals: {},
    me: "me",
  });
  work.add("card");
  const draw = (options: [string, string][]) =>
    work.part("card", options, (card) => {
      card.appendChild(work.choice("Lot", "lot", "L1", options, () => {}));
    });
  const shown = () =>
    page
      .querySelector("[data-field-lot]")!
      .querySelectorAll("option")
      .find((option) => (option as unknown as HTMLOptionElement).selected)!
      .textContent;
  draw([
    ["", "Choose"],
    ["L1", "Lot 1"],
  ]);
  assert.equal(shown(), "Lot 1");
  draw([["", "Choose"]]);
  assert.match(shown(), /no longer offered/);
});
