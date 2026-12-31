import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";

const { createUnsaved, mountUnsaved, warnBeforeClosing } = await import(
  "./unsaved.ts"
);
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
  const state = { full: false, blind: false, time: 0 };
  const size = (map: Map<string, string>) =>
    [...map].reduce((sum, one) => sum + one.join("").length, 0);
  let limit = Infinity;
  const place = {
    get length() {
      return kept.size;
    },
    key: (n: number) => [...kept.keys()][n] ?? null,
    getItem: (key: string) => kept.get(key) ?? null,
    setItem: (key: string, value: string) => {
      if (state.blind) throw new Error("SecurityError");
      // Full means that nothing fits on top of what is there.
      if (state.full && limit === Infinity) limit = size(kept);
      if (!state.full) limit = Infinity;
      const next = new Map(kept).set(key, value);
      if (size(next) > limit) throw new Error("QuotaExceededError");
      kept.set(key, value);
    },
    removeItem: (key: string) => void kept.delete(key),
  };
  const page = (
    send: (one: { id: string; tablet?: true }) => Promise<unknown> = () =>
      Promise.reject(failure(0)),
    me = "avery",
    name = "one",
  ) =>
    createUnsaved({
      name,
      me,
      storage: () => place,
      send,
      changed: () => undefined,
      now: () => state.time,
    });
  return { page, state, kept, place };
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

test("a full storage has kept some room, so every page still knows", () => {
  const { page, state } = browser();
  const [here, there] = [page(), page()];
  assert.equal(here.waits(), false);
  state.full = true;
  for (const n of [1, 2, 3]) here.put(`a${n}`, request("80", `meter-${n}`));
  assert.equal(there.list().length, 3);
  assert.equal(page().list().length, 3);
  // Without that room, the next one could be lost. So it is made before anybody starts.
  state.full = false;
  for (const { id } of there.list()) there.forget(id);
  assert.equal(here.waits(), false);
});

test("a browser that can keep nothing starts nothing", () => {
  const { page, state } = browser();
  state.blind = true;
  const here = page();
  assert.equal(here.waits(), true);
  here.put("a", request());
  assert.equal(here.list().length, 1);
  // It is written down as soon as that is possible.
  state.blind = false;
  assert.equal(here.waits(), true);
  assert.equal(page().list().length, 1);
  here.forget("a");
  assert.equal(here.waits(), false);
});

test("one measurement stands there once, and is settled under any key", () => {
  const { page } = browser();
  const here = page();
  here.put("a", request());
  here.put("b", request());
  // Another spelling of the same number.
  here.put("d", request("080.0"));
  here.put("c", request("80", "meter-2"));
  assert.deepEqual(
    here.list().map((one) => one.id),
    ["a", "c"],
  );
  here.settled(request());
  assert.deepEqual(
    here.list().map((one) => one.id),
    ["c"],
  );
});

test("its author sends it under its first key, before a start", async () => {
  const { page } = browser();
  const sent: string[] = [];
  let answers = false;
  const send = async ({ id }: { id: string }) => {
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
    // The sign-in changed on another page, so nobody judged it.
    const left = () => Promise.reject(failure(409, "session_changed"));
    await assert.rejects(offline.sendOrSave("a", body, left, signal));
    assert.equal(offline.readingsWait(), true);
    here.forget("a");
    // An answer is an answer.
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
    const canSee = true;
    const mine = { unsaved: here, me: "avery", canSettle, canSee };
    const alarm = mountUnsaved(root, mine);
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

test("who may not see readings hears only that one waits", () => {
  const { page } = browser();
  page().put("a", request());
  const dom = createPage();
  mountUnsaved(dom.root as unknown as HTMLElement, {
    unsaved: page(undefined, "blair"),
    me: "blair",
    canSettle: true,
    canSee: false,
  });
  const { textContent } = dom.page.querySelector("[data-unsaved]")!;
  assert.equal(textContent, "A water reading that somebody else entered.");
  // Nobody can say which meter to read again without seeing it.
  assert.equal(dom.page.querySelector("[data-settle-unsaved]"), null);
});

test("one from a tablet says so, and one from a stopped tablet is not sent", async () => {
  const { page } = browser();
  const sent: unknown[] = [];
  const here = page(async (one) => {
    sent.push([one.id, one.tablet ?? false]);
    if (one.tablet) throw failure(409, "device_revoked");
  });
  here.put("a", request(), true);
  here.put("b", request("80", "meter-2"));
  await here.send(true);
  assert.deepEqual(sent, [
    ["a", true],
    ["b", false],
  ]);
  assert.deepEqual(
    here.list().map((one) => [one.id, one.refused]),
    [["a", "device_revoked"]],
  );
});

test("one that somebody settled meanwhile is not sent", async () => {
  const { page } = browser();
  const sent: string[] = [];
  let answer: () => void = () => undefined;
  const here = page(async ({ id }) => {
    sent.push(id);
    await new Promise<void>((resolve) => (answer = resolve));
  });
  here.put("a", request());
  here.put("b", request("80", "meter-2"));
  const sending = here.send(true);
  await settle();
  // A manager had that meter read again.
  page(undefined, "manager").forget("b");
  answer();
  await sending;
  assert.deepEqual(sent, ["a"]);
});

test("a reading that the store refuses is not forgotten", async () => {
  const { page } = browser();
  const here = page();
  offline.useUnsaved(here);
  offline.useTablet({
    save: async () => {
      throw failure(409, "command_conflict");
    },
    view: () => ({ waiting: [], otherReadings: 0, unreadable: 0 }),
  } as never);
  try {
    const lost = () => Promise.reject(failure(503));
    const { signal } = new AbortController();
    await assert.rejects(offline.sendOrSave("a", body, lost, signal));
    assert.equal(here.list().length, 1);
  } finally {
    offline.useTablet(undefined);
    offline.useUnsaved(undefined);
  }
});
test("a reading is written down before it goes out", async () => {
  const { page, state } = browser();
  const [here, there] = [page(), page()];
  const { signal } = new AbortController();
  offline.useUnsaved(here);
  let answer: () => void = () => undefined;
  try {
    const sending = offline.sendOrSave(
      "a",
      body,
      async () => {
        await new Promise<void>((resolve) => (answer = resolve));
        return {};
      },
      signal,
    );
    await settle();
    // Nobody has it yet, whatever happens to this page. But it can still be answered.
    assert.equal(there.waits(), true);
    assert.deepEqual(there.overdue(), []);
    await there.send(true);
    assert.equal(there.list().length, 1);
    state.time = 16_000;
    assert.equal(page().overdue().length, 1);
    answer();
    await sending;
    assert.equal(there.waits(), false);
  } finally {
    offline.useUnsaved(undefined);
  }
});

test("a browser without room for a reading does not send it", async () => {
  const { page, state } = browser();
  const { signal } = new AbortController();
  let sent = 0;
  const send = async () => ({ sent: ++sent });
  offline.useUnsaved(page());
  const no = { detail: { code: "no_room" } };
  try {
    for (const how of ["full", "blind"] as const) {
      state[how] = true;
      await assert.rejects(offline.sendOrSave("a", body, send, signal), no);
      // It could lose the next one, too, so nothing starts there.
      assert.equal(offline.readingsWait(), true);
      state[how] = false;
    }
    assert.equal(sent, 0);
    await offline.sendOrSave("a", body, send, signal);
    assert.equal(sent, 1);
  } finally {
    offline.useUnsaved(undefined);
  }
});

test("two readings of one moment each have their own place", async () => {
  const { page, state } = browser();
  const [here, there] = [page(), page()];
  assert.equal(here.waits(), false);
  assert.equal(await here.begin("a", request()), "yes");
  state.full = true;
  // A repeat needs hardly any room.
  assert.equal(await there.begin("a", request("80.0")), "yes");
  // Until there is no room for one more. That one does not go out.
  let n = 0;
  while ((await there.begin(`b${n}`, request("80", `meter-b${n}`))) === "yes")
    n++;
  assert.equal(page().list().length, n + 1);
  assert.equal(there.waits(), true);
  // Another reading cannot take the number, and still stops everything.
  const before = there.list().length;
  assert.equal(await there.begin("a", request("90")), "command_conflict");
  assert.equal(there.list().length, before + 1);
});

test("what nobody judged stays, and a first refusal does not", async () => {
  const { page } = browser();
  const here = page();
  const { signal } = new AbortController();
  offline.useUnsaved(here);
  const say = (status: number) =>
    offline.sendOrSave(
      "a",
      body,
      () => Promise.reject(failure(status)),
      signal,
    );
  try {
    await assert.rejects(say(403));
    assert.equal(here.list().length, 0);
    // Without a status, the form keeps its number for the next try.
    await assert.rejects(say(429), (error: object) => !("status" in error));
    assert.equal(here.overdue().length, 1);
    // Another request is refused, and this one still waits.
    const wrong = { ...body, request: { ...request(), unit: "x" } };
    const no = () => Promise.reject(failure(422));
    await assert.rejects(offline.sendOrSave("b", wrong, no, signal));
    assert.deepEqual(
      here.list().map((one) => one.id),
      ["a"],
    );
    // Its first request can have arrived.
    await assert.rejects(say(403));
    assert.equal(here.list().length, 1);
    await assert.rejects(say(422));
    assert.equal(here.list().length, 0);
  } finally {
    offline.useUnsaved(undefined);
  }
});

test("a reading too large for the room that is left still stops", async () => {
  const { page, state } = browser();
  const here = page();
  assert.equal(here.waits(), false);
  state.full = true;
  const holds = Array.from({ length: 1000 }, (_, n) => `hold-${n}`.padEnd(36));
  const large = { ...request(), known_holds: holds };
  assert.equal(await here.begin("a", large), "no_room");
  // The next try has another number, and less room than the first one had.
  state.blind = true;
  assert.equal(await here.begin("b", large), "no_room");
  state.full = state.blind = false;
  // It was never sent. But somebody read the meter, and nobody has the value.
  const [left] = page().list();
  assert.deepEqual([left?.id, left?.refused], ["a", "no_room"]);
  assert.deepEqual(left?.request, request());
  assert.equal(page().waits(), true);
});

test("a reading that moves into the store is seen in one of both places", async () => {
  const { page } = browser();
  const [here, there] = [page(), page()];
  assert.equal(here.waits(), false);
  await here.begin("a", request());
  let stored = false;
  let seen = 0;
  let looks = 0;
  offline.useUnsaved(there);
  offline.useTablet({
    load: async () => {
      // What is there now. Reading it takes time, and meanwhile the reading moves here.
      const found = stored ? 1 : 0;
      await settle();
      if (looks++ === 0) {
        stored = true;
        here.settled(request());
      }
      seen = found;
    },
    send: async () => undefined,
    view: () => ({ waiting: [], otherReadings: seen, unreadable: 0 }),
  } as never);
  try {
    await assert.rejects(offline.sendReadingsFirst(), {
      detail: { code: "readings_unsent" },
    });
  } finally {
    offline.useTablet(undefined);
    offline.useUnsaved(undefined);
  }
});

test("a page is told of a move, however full the storage is", async () => {
  const { page, state } = browser();
  const [here, there] = [page(), page()];
  assert.equal(here.waits(), false);
  const holds = Array.from({ length: 500 }, (_, n) => `hold-${n}`.padEnd(36));
  state.full = true;
  // Its mark takes some of the room that was kept, and others take the rest.
  assert.equal(
    await here.begin("a", { ...request(), known_holds: holds }),
    "no_room",
  );
  while (
    (await here.begin(`${Math.random()}`, request(`${Math.random()}`))) ===
    "yes"
  );
  const before = there.moves();
  assert.notEqual(before, null);
  here.forget("a");
  assert.notEqual(there.moves(), before);
});

test("a page that alone knows of a reading warns before it closes", async () => {
  const { page, state } = browser();
  const here = page();
  const place = new EventTarget();
  const { signal } = new AbortController();
  warnBeforeClosing(place, here, signal);
  const close = () =>
    place.dispatchEvent(new Event("beforeunload", { cancelable: true }));
  assert.equal(close(), true);
  // The browser stops giving access after the value was typed.
  state.blind = true;
  assert.equal(await here.begin("a", request()), "no_room");
  assert.equal(close(), false);
  // Once it is written down, every page knows.
  state.blind = false;
  assert.equal(close(), true);
  assert.equal(page().list().length, 1);
});

test("a large reading leaves the kept room to the marks of others", async () => {
  const { page, state } = browser();
  const [here, there] = [page(), page()];
  assert.equal(here.waits(), false);
  const holds = Array.from({ length: 500 }, (_, n) => `hold-${n}`.padEnd(36));
  state.full = true;
  await here.begin("a", { ...request(), known_holds: holds });
  await there.begin("b", { ...request("81"), known_holds: holds });
  assert.equal(page().list().length, 2);
  // And the next form, which is open already, still has room for its own.
  assert.equal(page().noRoom(), false);
});

test("one that a manager settled never comes back with a late answer", async () => {
  const { page } = browser();
  const [here, there] = [page(), page()];
  const { signal } = new AbortController();
  let fail: (error: Error) => void = () => undefined;
  let saves = 0;
  offline.useUnsaved(here);
  offline.useTablet({ save: async () => ++saves > 0 } as never);
  try {
    const sending = offline.sendOrSave(
      "a",
      body,
      () => new Promise<object>((_, no) => (fail = no)),
      signal,
    );
    await settle();
    there.forget("a");
    fail(new Error("timeout"));
    await assert.rejects(sending);
    assert.deepEqual([saves, page().list().length], [0, 0]);
  } finally {
    offline.useTablet(undefined);
    offline.useUnsaved(undefined);
  }
});

test("nobody settles one while it goes out or waits for the store", async () => {
  const { page, state } = browser();
  const { signal } = new AbortController();
  const there = page(undefined, "manager");
  const settled: boolean[] = [];
  const here = page(async () => {
    settled.push(await there.settle("a"));
    throw failure(0);
  });
  offline.useUnsaved(here);
  offline.useTablet({
    save: async (
      _key: string,
      _body: unknown,
      _seen: unknown,
      _until: unknown,
      still: () => boolean,
    ) => {
      // It waits for its turn, and is asked for once more then.
      state.time += 60_000;
      const found = [still(), await there.settle("a")];
      there.forget("a");
      assert.deepEqual([...found, still()], [true, false, false]);
      throw failure(409);
    },
  } as never);
  try {
    const send = () => Promise.reject(new Error("timeout"));
    await assert.rejects(offline.sendOrSave("a", body, send, signal));
    assert.equal(page().list().length, 0);
    offline.useTablet(undefined);
    // The same goes for a repeat. Once it failed, it can be settled.
    await assert.rejects(offline.sendOrSave("a", body, send, signal));
    await here.send(true);
    assert.deepEqual(settled, [false]);
    assert.equal(await there.settle("a"), true);
    assert.equal(page().list().length, 0);
  } finally {
    offline.useTablet(undefined);
    offline.useUnsaved(undefined);
  }
});

test("one try that fails does not open a reading that another try still sends", async () => {
  const { page, state } = browser();
  const { signal } = new AbortController();
  const there = page(undefined, "manager");
  const [here, twin] = [page(), page()];
  here.put("a", request());
  let fail: (error: Error) => void = () => undefined;
  offline.useUnsaved(here);
  try {
    // The person presses the same request once more.
    const again = offline.sendOrSave(
      "a",
      body,
      () => new Promise<object>((_, no) => (fail = no)),
      signal,
    );
    await settle();
    assert.equal(await there.settle("a"), false);
    // Another tab of the same person tries, too, and fails at once.
    await twin.send(true);
    assert.equal(await there.settle("a"), false);
    fail(new Error("timeout"));
    await assert.rejects(again);
    assert.equal(await there.settle("a"), true);
    // A tab that died in the middle stops nobody for good.
    here.put("b", request());
    here.renew(request());
    assert.equal(await there.settle("b"), false);
    state.time += 26_000;
    assert.equal(await there.settle("b"), true);
  } finally {
    offline.useUnsaved(undefined);
  }
});

test("each try leaves its own mark, also for a large reading in a full storage", async () => {
  const { page, state, place } = browser();
  const [here, twin, there] = [page(), page(), page(undefined, "manager")];
  const large = {
    ...request(),
    known_holds: Array.from({ length: 100 }, (_, n) => `hold-${n}`.padEnd(36)),
  };
  here.put("a", large);
  assert.equal(here.noRoom(), false);
  state.full = true;
  assert.equal(here.renew(large), true);
  assert.equal(await there.settle("a"), false);
  // Both tabs look at the same moment. The first to fail takes away only its own mark.
  const { getItem } = place;
  let once = true;
  place.getItem = (key) => {
    const found = getItem(key);
    if (once && key.startsWith("di-care-unsaved/one/a")) {
      once = false;
      here.renew(large);
    }
    return found;
  };
  assert.equal(twin.renew(large), true);
  twin.failed(large);
  assert.equal(await there.settle("a"), false);
  here.failed(large);
  // A try that begins while a manager settles it wins, and the reading stays.
  const { removeItem } = place;
  place.removeItem = (key) => {
    if (key.startsWith("di-care-unsaved/one/a")) here.renew(large);
    removeItem(key);
  };
  assert.equal(await there.settle("a"), false);
  assert.equal(page().list().length, 1);
  place.removeItem = removeItem;
  here.failed(large);
  assert.equal(await there.settle("a"), true);
  assert.equal(page().list().length, 0);
});

test("a form that is still open cannot send what a manager settled", async () => {
  const { page } = browser();
  const [here, there] = [page(), page(undefined, "manager")];
  const { signal } = new AbortController();
  let sent = 0;
  const send = () => Promise.reject(new Error(`timeout ${++sent}`));
  offline.useUnsaved(here);
  try {
    await assert.rejects(offline.sendOrSave("a", body, send, signal));
    assert.equal(await there.settle("a"), true);
    const no = { status: 409, detail: { code: "settled_meanwhile" } };
    // Neither the same request nor the same reading with another number.
    for (const key of ["a", "b"])
      await assert.rejects(offline.sendOrSave(key, body, send, signal), no);
    assert.deepEqual([sent, page().list().length], [1, 0]);
    // A new look at the meter is another reading.
    const next = {
      ...body,
      request: { ...request(), captured_at: "2026-12-24T11:45:00Z" },
    };
    await assert.rejects(offline.sendOrSave("c", next, send, signal));
    assert.equal(sent, 2);
  } finally {
    offline.useUnsaved(undefined);
  }
});

test("a clock that is set back does not end a try", async () => {
  const { page, state } = browser();
  const [here, there] = [page(), page(undefined, "manager")];
  state.time = 100_000;
  here.put("a", request());
  here.renew(request());
  state.time = 10_000;
  assert.equal(await there.settle("a"), false);
  // But it does not last until that time comes again.
  state.time += 26_000;
  assert.equal(await there.settle("a"), true);
});

test("two pages that look for room at the same moment both find some", async () => {
  const { page, state, place } = browser();
  const [here, there] = [page(), page()];
  assert.equal(here.waits(), false);
  state.full = true;
  const known_holds = Array.from({ length: 100 }, () => "h".repeat(36));
  const { getItem } = place;
  let once = true;
  let other: Promise<unknown> = Promise.resolve();
  place.getItem = (key) => {
    const found = getItem(key);
    // The other page takes its room right after this one looked.
    if (once && key.startsWith("di-care-unsaved-spare")) {
      once = false;
      other = there.begin("b", { ...request("90"), known_holds });
    }
    return found;
  };
  await here.begin("a", { ...request(), known_holds });
  await other;
  assert.equal(page().list().length, 2);
});

test("what a try leaves behind goes away", async () => {
  const { page, state, kept } = browser();
  const marks = () => [...kept.keys()].filter((key) => key.includes("-try/"));
  const here = page(async () => ({}));
  here.put("a", request());
  await here.send(true);
  assert.deepEqual(marks(), []);
  // Also of a page that died.
  const dead = page();
  dead.put("b", request());
  dead.renew(request());
  dead.forget("c");
  assert.equal(marks().length, 1);
  here.settled(request());
  state.time += 60_000;
  await here.send(true);
  assert.deepEqual(marks(), []);
});

test("a first request is protected from the start, whatever the clock says", async () => {
  const { page, state } = browser();
  const [here, there] = [page(), page(undefined, "manager")];
  state.time = 100_000;
  await here.begin("a", request());
  state.time = 10_000;
  assert.equal(await there.settle("a"), false);
  here.failed(request());
  assert.equal(await there.settle("a"), true);
});

test("a repeat and a manager who settles it never both win", async () => {
  for (const first of ["repeat", "manager"]) {
    const { page } = browser();
    const [here, there] = [page(), page(undefined, "manager")];
    here.put("a", request());
    const repeat = () => here.begin("a", request());
    const settles = () => there.settle("a");
    const [began, ended] =
      first === "repeat"
        ? await Promise.all([repeat(), settles()])
        : (await Promise.all([settles(), repeat()])).reverse();
    assert.deepEqual(
      [began, ended],
      first === "repeat" ? ["yes", false] : ["settled_meanwhile", true],
    );
    assert.equal(page().list().length, first === "repeat" ? 1 : 0);
  }
});

test("a settled reading stays settled, however long its form is open", async () => {
  const { page, state } = browser();
  const here = page();
  here.put("a", request());
  assert.equal(await here.settle("a"), true);
  state.time += 30 * 86_400_000;
  assert.equal(await here.begin("c", request("70", "meter-2")), "yes");
  assert.equal(await here.begin("a", request()), "settled_meanwhile");
});

test("whoever goes on without a reading is told that it can still arrive", () => {
  const { page } = browser();
  const here = page();
  here.put("a", request());
  const dom = createPage();
  const view = mountUnsaved(dom.root as never, {
    unsaved: here,
    me: "manager",
    canSettle: true,
    canSee: true,
  });
  assert.match(
    dom.page.textContent ?? "",
    /can still arrive\. Then it counts, and a value above the limit puts the loop on hold/,
  );
  view.close();
});

test("a second reading under a number that is taken stops until it is settled", async () => {
  const { page } = browser();
  const [here, there] = [page(), page(undefined, "manager")];
  assert.equal(await here.begin("a", request("20")), "yes");
  assert.equal(await here.begin("a", request("80")), "command_conflict");
  // The first one arrives. Every page still knows of the second.
  here.settled(request("20"));
  const [left, ...more] = there.list();
  assert.deepEqual([left?.request?.value, more.length], ["80", 0]);
  assert.equal(there.waits(), true);
  assert.equal(there.overdue().length, 1);
  // The server knows this number for something else, so it never goes out under it.
  assert.equal(await here.begin("a", request("80")), "command_conflict");
  assert.equal(there.list().length, 1);
  // With a number of its own, it can go out.
  assert.equal(await here.begin("b", request("80")), "yes");
  assert.deepEqual(
    there.list().map((one) => one.id),
    ["b"],
  );
});

test("a manager can settle a reading whose number was taken", async () => {
  const { page } = browser();
  const [here, there] = [page(), page(undefined, "manager")];
  await here.begin("a", request("20"));
  await here.begin("a", request("80"));
  here.settled(request("20"));
  assert.equal(await there.settle(there.list()[0]!.id), true);
  assert.equal(here.waits(), false);
});

test("a reading that waits already cannot go out under the number of another", async () => {
  const { page } = browser();
  const here = page();
  here.put("a", request("80"));
  here.put("b", request("20"));
  assert.equal(await here.begin("a", request("20")), "command_conflict");
  assert.equal(here.list().length, 2);
  // Under its own number it can.
  assert.equal(await here.begin("b", request("20")), "yes");
});

test("a refusal forgets only the reading that was refused", () => {
  const { page } = browser();
  const here = page();
  here.put("a", request("80"));
  here.forget("a", request("20"));
  assert.equal(here.list().length, 1);
  here.forget("a", request("80"));
  assert.equal(here.list().length, 0);
});

test("a late answer to one reading leaves another under its number alone", async () => {
  for (const late of ["taken", "refused"]) {
    const { page } = browser();
    let answer = () => {};
    const waits = new Promise<void>((yes, no) => {
      answer = () => (late === "taken" ? yes() : no(failure(409, "stale")));
    });
    const here = page(() => waits);
    const there = page();
    here.put("a", request("20"));
    const sent = here.send(true);
    await Promise.resolve();
    // A try by hand was faster, and the number is free for another reading.
    there.settled(request("20"));
    assert.equal(await there.begin("a", request("80")), "yes");
    answer();
    await sent;
    const [left, ...more] = there.list();
    assert.equal(more.length, 0);
    assert.equal(left?.request?.value, "80");
    assert.equal(left?.refused, undefined);
  }
});

test("a manager settles the reading that was shown, and no later one", async () => {
  const { page } = browser();
  const [here, there] = [page(), page(undefined, "manager")];
  here.put("a", request("20"));
  here.settled(request("20"));
  here.put("a", request("80"));
  assert.equal(await there.settle("a", request("20")), true);
  assert.equal(there.list()[0]?.request?.value, "80");
});

test("whoever removes one reading cannot remove another at the same moment", async () => {
  const { page, place } = browser();
  const [here, there] = [page(async () => ({})), page()];
  here.put("a", request("20"));
  // Just before the first page removes it, the number goes to another reading.
  const { removeItem } = place;
  let once = true;
  place.removeItem = (key) => {
    if (once && key.startsWith("di-care-unsaved/one/a")) {
      once = false;
      there.settled(request("20"));
      there.put("a", request("80"));
    }
    removeItem(key);
  };
  await here.send(true);
  assert.equal(once, false);
  assert.deepEqual(
    page()
      .list()
      .map((one) => one.request?.value),
    ["80"],
  );
});

test("each settled reading stays settled, also if two had one number", async () => {
  const { page } = browser();
  const [here, there] = [page(), page(undefined, "manager")];
  for (const value of ["20", "80"]) {
    here.put("a", request(value));
    assert.equal(await there.settle("a", request(value)), true);
  }
  for (const value of ["20", "80", "20.0"])
    for (const id of ["a", "b"])
      assert.equal(
        await here.begin(id, request(value)),
        "settled_meanwhile",
        `${value} ${id}`,
      );
});

test("a reading that an earlier version kept is still there and can be settled", async () => {
  const { page, kept } = browser();
  const old = { me: "avery", request: request() };
  kept.set("di-care-unsaved/one/a", JSON.stringify(old));
  const here = page();
  assert.equal(here.list()[0]?.request?.value, "80");
  here.failed(request());
  assert.equal(here.list().length, 1);
  assert.equal(await here.settle("a"), true);
  assert.equal(page().list().length, 0);
  assert.equal(kept.has("di-care-unsaved/one/a"), false);
});

test("a reading that an earlier version kept waits for a person and is never sent", async () => {
  const { page, kept } = browser();
  const old = { me: "avery", request: request("20"), tablet: true };
  kept.set("di-care-unsaved/one/a", JSON.stringify(old));
  const sent: string[] = [];
  const here = page(async (one) => sent.push(one.id));
  // Nothing shows whether its value is still the one that was read.
  for (const _ of "12") {
    await here.send(true);
    here.failed(request("20"));
  }
  assert.deepEqual(sent, []);
  assert.equal(here.waits(), true);
  assert.equal(here.list()[0]?.refused, "unverified");
  // Its author can go on without it after reading the meter again.
  assert.equal(await here.settle("a"), true);
  assert.equal(here.waits(), false);
});

test("one that got damaged can still be settled", async () => {
  const { page, kept } = browser();
  const here = page();
  here.put("a", request());
  const key = [...kept.keys()].find((one) =>
    one.startsWith("di-care-unsaved/"),
  );
  kept.set(key!, "{");
  const [left] = here.list();
  assert.equal(left?.request, null);
  assert.equal(await here.settle(left!.id), true);
  assert.equal(page().list().length, 0);
});

test("an entry with any damaged field is never sent", async () => {
  // Whatever a first request and a refusal write down.
  const made = async (field: string) => {
    const one = browser();
    const here = one.page(() => Promise.reject(failure(422, "wrong_unit")));
    assert.equal(await here.begin("a", request(), true), "yes");
    one.state.time = 60_000;
    if (field === "refused") await here.send(true);
    const [key, text] = [...one.kept].find(([key]) =>
      key.startsWith("di-care-unsaved/one/a"),
    )!;
    return { ...one, key, text };
  };
  for (const field of ["me", "request", "tablet", "at", "refused", "sum"]) {
    const { page, kept, key, text } = await made(field);
    assert.ok(text.includes(`"${field}":`), field);
    kept.set(key, text.replace(`"${field}":`, `"${field}e":`));
    const sent: string[] = [];
    const here = page(async (one) => sent.push(one.id));
    await here.send(true);
    assert.deepEqual(sent, [], field);
    assert.equal(here.waits(), true, field);
  }
});

test("a form that is still open cannot send what got damaged and was settled", async () => {
  for (const damaged of ["{", "null", '{"me":"casey"}']) {
    const { page, kept } = browser();
    const form = page();
    assert.equal(await form.begin("a", request()), "yes");
    form.failed(request());
    const key = [...kept.keys()].find((one) =>
      one.startsWith("di-care-unsaved/one/"),
    )!;
    kept.set(key, damaged);
    const manager = page(undefined, "casey");
    assert.equal(await manager.settle(manager.list()[0]!.id, null), true);
    assert.equal(manager.waits(), false);
    assert.equal(await form.begin("a", request()), "settled_meanwhile");
    assert.equal(form.renew(request()), false);
    // Another measurement is still welcome.
    assert.equal(await form.begin("b", request("90")), "yes");
  }
});

test("one entry that is only half there hides no other", async () => {
  for (const change of [
    { value: undefined },
    { value: 80 },
    { captured_at: null },
    { unit: 1 },
  ]) {
    const { page, kept } = browser();
    const half = { me: "avery", request: { ...request(), ...change } };
    kept.set("di-care-unsaved/one/a", JSON.stringify(half));
    const here = page();
    here.put("b", request("90"));
    assert.deepEqual(
      here.list().map((one) => one.request?.value),
      [undefined, "90"],
    );
    assert.equal(here.waits(), true);
    assert.equal(await here.settle("a"), true);
    assert.equal(here.list().length, 1);
  }
});

test("a late failure does not bring back what a manager settled", async () => {
  const { page, state, place, kept } = browser();
  let sent = 0;
  const here = page(async () => ({ sent: ++sent }));
  const there = page(undefined, "manager");
  await here.begin("a", request(), true);
  state.time += 60_000;
  const before = new Map(kept);
  assert.equal(await there.settle("a"), true);
  // The first page had looked just before that, and writes just after it.
  const { getItem, key: keyOf, setItem } = place;
  const length = Object.getOwnPropertyDescriptor(place, "length")!;
  place.getItem = (key) => before.get(key) ?? null;
  place.key = (n) => [...before.keys()][n] ?? null;
  Object.defineProperty(place, "length", {
    configurable: true,
    get: () => before.size,
  });
  place.setItem = (key, value) => {
    Object.assign(place, { getItem, key: keyOf, setItem });
    Object.defineProperty(place, "length", length);
    place.setItem(key, value);
  };
  here.failed(request(), true);
  assert.equal(page().list().length, 0);
  await here.send(true);
  assert.equal(sent, 0);
});

test("nothing that stays after a decision tells what was measured", async () => {
  const { page, kept } = browser();
  const here = page();
  here.put("a", request("80.25", "meter-77"));
  here.renew(request("80.25", "meter-77"));
  here.failed(request("80.25", "meter-77"));
  assert.equal(await here.settle("a"), true);
  const left = [...kept].flat().map(decodeURIComponent).join(" ");
  for (const word of ["80.25", "meter-77", "2026-12-24"])
    assert.equal(left.includes(word), false, word);
});

test("a settled reading never stands for another one", async () => {
  const { page } = browser();
  const here = page();
  const meter_id = "12345678-1234-4234-8234-123456789abc";
  const at = (value: string, captured_at: string) => ({
    ...request(value, meter_id),
    captured_at,
  });
  // These two once had the same short name.
  const low = at("20", "2026-12-03T16:16:58.768Z");
  const high = at("80", "2026-12-04T02:21:25.515Z");
  here.put("a", low);
  assert.equal(await here.settle("a"), true);
  assert.equal(await here.begin("b", high), "yes");
});

test("a value that was changed in the storage is never sent", async () => {
  const { page, kept } = browser();
  const sent: string[] = [];
  const here = page(async (one) => sent.push(one.id));
  here.put("a", request("80"));
  const [key, text] = [...kept].find(([one]) =>
    one.startsWith("di-care-unsaved/one/a"),
  )!;
  kept.set(key, text.replace('"80"', '"20"'));
  assert.equal(here.list()[0]?.request, null);
  await here.send(true);
  assert.deepEqual(sent, []);
  assert.equal(here.waits(), true);
  assert.equal(await here.settle(here.list()[0]!.id), true);
  assert.equal(here.list().length, 0);
});

test("an entry whose author or tablet was changed is never sent", async () => {
  for (const [from, to] of [
    ['"me":"casey"', '"me":"avery"'],
    [',"tablet":true', ""],
  ] as const) {
    const { page, kept } = browser();
    const sent: string[] = [];
    page(undefined, "casey").put("a", request(), true);
    const [key, text] = [...kept].find(([one]) =>
      one.startsWith("di-care-unsaved/one/a"),
    )!;
    assert.ok(text.includes(from));
    kept.set(key, text.replace(from, to));
    for (const me of ["avery", "casey"]) {
      const here = page(async (one) => sent.push(one.id), me);
      await here.send(true);
      // It still stands for a reading, so everything stops.
      assert.equal(here.waits(), true);
    }
    assert.deepEqual(sent, []);
  }
});
