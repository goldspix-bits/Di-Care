import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";

const { createUnsaved, mountUnsaved } = await import("./unsaved.ts");
const offline = await import("./offline.ts");

const request = (value = "80", meter_id = "meter-1") => ({
  meter_id,
  value,
  unit: "ppm",
  captured_at: "2026-12-24T11:30:00Z",
});
const body = { kind: "reading" as const, request: request() };
const failure = (status: number, code = "") =>
  Object.assign(new Error("no"), { status, detail: { code } });

function browser() {
  const kept = new Map<string, string>();
  const state = { full: false };
  const place = {
    get length() {
      return kept.size;
    },
    key: (n: number) => [...kept.keys()][n] ?? null,
    getItem: (key: string) => kept.get(key) ?? null,
    setItem: (key: string, value: string) => {
      if (state.full) throw new Error("QuotaExceededError");
      kept.set(key, value);
    },
    removeItem: (key: string) => void kept.delete(key),
  };
  const page = (
    send: (id: string) => Promise<unknown> = () => Promise.reject(failure(0)),
    me = "avery",
    name = "one",
  ) =>
    createUnsaved({
      name,
      me,
      storage: () => place,
      send,
      changed: () => undefined,
    });
  return { page, state, kept };
}

test("a reading that nobody has stops every page of this browser", async () => {
  const { page } = browser();
  const [here, there] = [page(), page()];
  here.put("a", request());
  assert.deepEqual(
    there.list().map((one) => one.id),
    ["a"],
  );
  // Also after the page was loaded again, but not at another centre.
  assert.equal(page().list().length, 1);
  assert.equal(page(undefined, "avery", "two").list().length, 0);
  offline.useUnsaved(there);
  try {
    assert.equal(offline.readingsWait(), true);
    await assert.rejects(offline.sendReadingsFirst(), {
      detail: { code: "readings_unsent" },
    });
    here.forget("a");
    assert.equal(offline.readingsWait(), false);
    await offline.sendReadingsFirst();
  } finally {
    offline.useUnsaved(undefined);
  }
});

test("without any storage, this page still knows", () => {
  const { page, state } = browser();
  state.full = true;
  const here = page();
  here.put("a", request());
  assert.equal(here.list().length, 1);
  here.settled("a", request());
  assert.equal(here.list().length, 0);
});

test("one measurement stands there once, and is settled under any key", () => {
  const { page } = browser();
  const here = page();
  here.put("a", request());
  here.put("b", request());
  here.put("c", request("80", "meter-2"));
  assert.deepEqual(
    here.list().map((one) => one.id),
    ["a", "c"],
  );
  here.settled("z", request());
  assert.deepEqual(
    here.list().map((one) => one.id),
    ["c"],
  );
});

test("its author sends it under its first key, before a start", async () => {
  const { page } = browser();
  const sent: string[] = [];
  let answers = false;
  const send = async (id: string) => {
    if (!answers) throw failure(503);
    sent.push(id);
  };
  const mine = page(send);
  mine.put("a", request());
  await page(send, "blair").send(true);
  await mine.send(true);
  assert.equal(mine.list().length, 1);
  answers = true;
  await page(send, "blair").send(true);
  assert.deepEqual(sent, []);
  offline.useUnsaved(mine);
  try {
    await offline.sendReadingsFirst();
    assert.deepEqual(sent, ["a"]);
  } finally {
    offline.useUnsaved(undefined);
  }
});

test("one that the server refused waits for a person", async () => {
  const { page } = browser();
  let asked = 0;
  const here = page(() => {
    asked++;
    return Promise.reject(failure(422, "wrong_unit"));
  });
  here.put("a", request());
  await here.send(true);
  await here.send(true);
  assert.equal(asked, 1);
  assert.equal(here.list()[0]!.refused, "wrong_unit");
});

test("what this browser cannot read any more still stops", () => {
  const { page, kept } = browser();
  kept.set("di-care-unsaved/one/a", "{");
  assert.deepEqual(page().list(), [{ id: "a", me: "", request: null }]);
});

test("an online reading without an answer stops, set up or not", async () => {
  const { page } = browser();
  const here = page();
  offline.useUnsaved(here);
  const signal = new AbortController().signal;
  try {
    const lost = () => Promise.reject(failure(503));
    for (const saves of [undefined, false, "throws"] as const) {
      offline.useTablet(
        saves === undefined
          ? undefined
          : ({
              save: async () => {
                if (saves === "throws") throw new Error("QuotaExceededError");
                return saves;
              },
              view: () => ({ waiting: [], otherReadings: 0, unreadable: 0 }),
            } as never),
      );
      await assert.rejects(offline.sendOrSave("a", body, lost, signal));
      assert.equal(offline.readingsWait(), true, String(saves));
      await offline.sendOrSave("a", body, async () => ({}), signal);
      assert.equal(offline.readingsWait(), false, String(saves));
    }
    // An answer is an answer, and other entries are not readings.
    const no = () => Promise.reject(failure(422, "wrong_unit"));
    await assert.rejects(offline.sendOrSave("a", body, no, signal));
    assert.equal(here.list().length, 0);
  } finally {
    offline.useTablet(undefined);
    offline.useUnsaved(undefined);
  }
});

test("each one is named, and settled by a manager or the author of a refused one", async () => {
  for (const canSettle of [true, false]) {
    const { page } = browser();
    const here = page(() => Promise.reject(failure(422, "wrong_unit")));
    here.put("a", request());
    await here.send(true);
    here.put("b", request("90", "meter-2"));
    const dom = createPage();
    const root = dom.root as unknown as HTMLElement;
    const alarm = mountUnsaved(root, { unsaved: here, me: "avery", canSettle });
    const find = (selector: string) =>
      (dom.root as unknown as FakeElement).querySelector(selector);
    assert.match(find('[data-unsaved="a"]')!.textContent, /meter-1: 80 ppm/);
    assert.match(find('[data-unsaved="a"]')!.textContent, /wrong unit/);
    assert.match(find('[data-unsaved="b"]')!.textContent, /meter-2: 90 ppm/);
    assert.equal(find('[data-settle-unsaved="b"]') !== null, canSettle);
    find('[data-settle-unsaved="a"]')!.click();
    await settle();
    alarm.render();
    assert.deepEqual(
      here.list().map((one) => one.id),
      ["b"],
    );
    here.forget("b");
    alarm.render();
    assert.equal(find("[data-unsaved-note]"), null);
    alarm.close();
  }
});
