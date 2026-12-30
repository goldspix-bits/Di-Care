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

test("a typed time is one moment, or the form asks which", () => {
  const zone = process.env.TZ;
  process.env.TZ = "America/New_York";
  try {
    const { root, page } = createPage();
    const work = createWork(root, {
      render: () => {},
      look: async () => {},
      refusals: {},
      me: "me",
    });
    let typed = "";
    work.add("card");
    const draw = (shows: number) =>
      work.part("card", shows, (card) => {
        card.appendChild(
          work.input("Ended", "ended", typed, (value) => (typed = value), {
            type: "datetime-local",
          }),
        );
      });
    draw(1);
    const enter = (value: string) => {
      const field = page.querySelector("[data-field-ended]")!;
      field.value = value;
      field.dispatchEvent({ type: "input" });
    };
    const which = () => page.querySelector("[data-field-which-ended]");
    const moment = () => work.moment(typed);
    assert.equal(moment(), null);
    enter("2026-07-01T10:00");
    assert.equal(moment(), "2026-07-01T14:00:00.000Z");
    assert.equal(which(), null);
    enter("2026-03-08T02:30");
    assert.equal(moment(), null);
    assert.match(page.textContent, /did not exist/);
    enter("2026-11-01T01:30");
    assert.equal(moment(), null);
    which()!.value = "2026-11-01T06:30:00.000Z";
    which()!.dispatchEvent({ type: "change" });
    assert.equal(moment(), "2026-11-01T06:30:00.000Z");
    // Drawn again, the choice is still there. Another time needs another one.
    draw(2);
    assert.equal(moment(), "2026-11-01T06:30:00.000Z");
    assert.ok(
      which()!.children.some(
        (one) =>
          (one as never as { selected: boolean; value: string }).selected &&
          (one as never as { value: string }).value ===
            "2026-11-01T06:30:00.000Z",
      ),
    );
    enter("2026-11-01T01:45");
    assert.equal(moment(), null);
  } finally {
    if (zone === undefined) delete process.env.TZ;
    else process.env.TZ = zone;
  }
});

test("half a date or time is never sent as none", async () => {
  const { root, page } = createPage();
  let sent = 0;
  const draw = () =>
    work.part("card", null, (card) => {
      work.result(card, "card");
      card.appendChild(work.input("On", "on", "", () => {}, { type: "date" }));
    });
  const work = createWork(root, {
    render: draw,
    look: async () => {},
    refusals: {},
    me: "me",
  });
  work.add("card");
  draw();
  const run = async () => `${++sent}`;
  Object.assign(page.querySelector("[data-field-on]")!, {
    validity: { badInput: true },
  });
  await work.submit("card", run);
  assert.equal(sent, 0);
  assert.match(page.textContent, /not complete/);
  await work.submit("card", run);
  assert.equal(sent, 1);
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
