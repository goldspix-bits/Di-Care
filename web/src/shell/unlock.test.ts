import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";

const { mountCode, mountUnlock } = await import("./unlock.ts");

function using(mount: (root: HTMLElement) => unknown) {
  const { page, root } = createPage();
  mount(root);
  const at = (selector: string) =>
    page.querySelector(selector) as FakeElement | null;
  const click = async (selector: string) => {
    at(selector)!.click();
    await settle();
  };
  const fill = (name: string, value: string) => {
    const node = at(`[data-field-${name}]`)!;
    node.value = value;
    node.dispatchEvent({ type: "input" });
  };
  return { at, click, fill, text: () => page.textContent };
}
const people = [
  { id: "1", name: "Asha" },
  { id: "2", name: "Bela" },
];

test("a person picks their name and enters six digits", async () => {
  const sent: string[][] = [];
  const page = using((root) =>
    mountUnlock(root, {
      people,
      unlock: async (...given) => void sent.push(given),
    }),
  );
  assert.equal(page.at("[data-field-code]"), null);
  await page.click('[data-person="Bela"]');
  page.fill("code", "12345");
  await page.click("[data-unlock]");
  assert.equal(sent.length, 0);
  assert.match(page.text(), /six digits/);
  page.fill("code", "271828");
  await page.click("[data-unlock]");
  assert.deepEqual(sent, [["2", "271828"]]);
});

test("a wrong code is cleared and never called an ended session", async () => {
  const page = using((root) =>
    mountUnlock(root, {
      people,
      unlock: async () => {
        throw { status: 401, detail: { code: "login_required" } };
      },
    }),
  );
  await page.click('[data-person="Asha"]');
  page.fill("code", "271828");
  await page.click("[data-unlock]");
  assert.match(page.text(), /not accepted/);
  assert.equal(page.at("[data-field-code]")!.value, "");
  // The next person never sees what was typed before.
  page.fill("code", "999");
  await page.click('[data-person="Bela"]');
  assert.equal(page.at("[data-field-code]")!.value, "");
});

test("a new code is entered twice and says how long it works", async () => {
  const sent: string[][] = [];
  const page = using((root) =>
    mountCode(root, {
      name: null,
      setCode: async (...given) => void sent.push(given),
    }),
  );
  await page.click("[data-choose-code]");
  assert.match(page.text(), /12 hours after your sign-in/);
  page.fill("code-name", " Asha ");
  page.fill("code-new", "271828");
  page.fill("code-again", "271829");
  await page.click("[data-save-code]");
  assert.equal(sent.length, 0);
  page.fill("code-new", "271828");
  page.fill("code-again", "271828");
  await page.click("[data-save-code]");
  assert.deepEqual(sent, [["Asha", "271828"]]);
  assert.match(page.text(), /Asha can now unlock/);
  assert.match(page.text(), /Change my code/);
});

test("a refused code explains itself", async () => {
  const page = using((root) =>
    mountCode(root, {
      name: "Asha",
      setCode: async () => {
        throw { status: 422, detail: { code: "code_too_simple" } };
      },
    }),
  );
  await page.click("[data-choose-code]");
  page.fill("code-new", "123456");
  page.fill("code-again", "123456");
  await page.click("[data-save-code]");
  assert.match(page.text(), /easy to guess/);
});

test("the page hears that somebody began to enter a code", async () => {
  let begun = 0;
  const page = using((root) =>
    mountUnlock(root, {
      people,
      begun: () => begun++,
      unlock: async () => {},
    }),
  );
  assert.equal(begun, 0);
  await page.click('[data-person="Asha"]');
  assert.equal(begun, 1);
});

test("digits that are no longer shown are not sent either", async () => {
  const sent: string[][] = [];
  const page = using((root) =>
    mountCode(root, {
      name: null,
      setCode: async (...given) => void sent.push(given),
    }),
  );
  await page.click("[data-choose-code]");
  page.fill("code-new", "271828");
  page.fill("code-again", "271828");
  await page.click("[data-save-code]");
  assert.equal(page.at("[data-field-code-new]")!.value, "");
  page.fill("code-name", "Asha");
  await page.click("[data-save-code]");
  assert.deepEqual(sent, []);
});
