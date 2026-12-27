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
  // The browser stops typing at the longest text that is saved whole.
  const { maxLength } = field as unknown as { maxLength: number };
  assert.equal(toCode("9".repeat(maxLength)).length, maxLength + 3);
  assert.ok(maxLength + 3 <= 64);
});

test("a text that is too long is never cut in silence", () => {
  assert.equal(toCode("a".repeat(64)).length, 64);
  assert.equal(toCode("a".repeat(65)), "");
});
