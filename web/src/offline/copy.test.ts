import assert from "node:assert/strict";
import test from "node:test";
import { createPage, type FakeElement } from "../testing/page.ts";
import type {
  Device,
  EntryBody,
  Row,
  Sealed,
  Server,
  Shelf,
  TabletView,
} from "./types.ts";

const { createTablet } = await import("./tablet.ts");
const { mountStrip, outcome } = await import("./strip.ts");
const { readOrCopy, useTablet } = await import("./offline.ts");

const reading = (): EntryBody =>
  ({ kind: "reading", request: { value: "0.05" } }) as EntryBody;
const START = Date.parse("2026-12-24T08:00:00Z");
const use = (serial = "SERIAL-9"): EntryBody => ({
  kind: "use",
  session_id: "session-1",
  request: {
    occurred_at: "2026-12-24T08:00:00Z",
    serial,
    serial_version: 1,
    capture: "barcode",
    capture_reason: null,
    byo_check: null,
    kit: { recipe_id: "kit", components: [] },
  },
});
const serial = (code: string) => ({ serial: code, in_use: false });
const COPY = {
  taken_at: "2026-12-24T08:00:00Z",
  sessions: [
    { session_id: "session-1", source_booking_id: "B-1", patient_ref: "PAT-7" },
    { session_id: "session-2", source_booking_id: "B-2", patient_ref: "PAT-8" },
  ],
  kits: [],
  serials: [serial("SERIAL-9"), serial("SERIAL-10")],
  lots: [],
  complete: true,
};
const failure = (status: number) => Object.assign(new Error(), { status });

// Behaves like the browser's storage: one step is saved whole or not at all.
function memory() {
  const held = {
    device: null as Device | null,
    rows: [] as Row[],
    last: 0,
    copy: null as Sealed | null,
    facts: null as Sealed | null,
    asked: null as string | null,
    asks: 0,
    full: false,
  };
  const shelf: Shelf = {
    device: async () => held.device,
    begin: async (first) => (held.device ??= first),
    enrolled: async () => {
      held.device = { ...held.device!, enrolled: true };
    },
    stopped: async () => {
      held.device = { ...held.device!, stopped: true };
    },
    add: async (row) => {
      if (held.full) throw new Error("QuotaExceededError");
      held.rows.push({
        ...row,
        sequence: ++held.last,
        status: null,
        reason: null,
      });
    },
    rows: async () => held.rows.map((row) => ({ ...row })),
    settle: async (id, status, reason) => {
      held.rows = held.rows.map((row) =>
        row.event_id === id ? { ...row, status, reason } : row,
      );
    },
    remove: async (id) => {
      held.rows = held.rows.filter((row) => row.event_id !== id);
    },
    close: () => undefined,
  };
  const copies = {
    copy: async () => held.copy,
    keepCopy: async (copy: Sealed | null) => {
      held.copy = copy;
    },
    facts: async () => held.facts,
    keepFacts: async (facts: Sealed | null) => {
      held.facts = facts;
    },
    ask: async () => (held.asked ??= `ask-${++held.asks}`),
    asked: async () => held.asked,
    forget: async () => {
      held.copy = held.asked = null;
    },
  };
  return { held, shelf, copies };
}
type Sent = Parameters<Server["sync"]>[1];
async function setup(
  answer: (events: Sent) => unknown = (events) => ({
    results: events.map(({ sequence, event_id }) => ({
      sequence,
      event_id,
      status: "accepted",
      reason: null,
    })),
  }),
  options: {
    me?: string;
    store?: ReturnType<typeof memory>;
    scans?: boolean;
  } = {},
) {
  const store = options.store ?? memory();
  const seen = {
    sent: [] as Sent[],
    enrolled: [] as string[],
    own: [] as string[],
    refuse: undefined as Error | undefined,
    stopped: 0,
    time: START,
    copies: 0,
    copy: (): unknown => COPY,
  };
  const known = new Set<string>();
  let ids = 0;
  const tablet = createTablet({
    shelf: store.shelf,
    copies:
      options.scans === false
        ? undefined
        : {
            copy: () => store.copies.copy(),
            keepCopy: (copy) => store.copies.keepCopy(copy),
            facts: () => store.copies.facts(),
            keepFacts: (facts) => store.copies.keepFacts(facts),
            ask: () => store.copies.ask(),
            asked: () => store.copies.asked(),
            forget: () => store.copies.forget(),
            fetch: async () => {
              seen.copies++;
              return (await seen.copy()) as never;
            },
          },
    me: options.me ?? "avery",
    changed: () => undefined,
    dropCopy: () => store.copies.forget(),
    facts: store.copies,
    stopped: () => seen.stopped++,
    now: () => seen.time,
    createId: () => `id-${++ids}`,
    alone: (_name, work) => work(),
    server: {
      sync: async (_device, events) => {
        seen.sent.push(events);
        return (await answer(events)) as never;
      },
      compares: true,
      own: async (key) => {
        seen.own.push(key);
        if (seen.refuse) throw seen.refuse;
      },
      known: async (key) => known.has(key),
      enrol: async (device) => {
        seen.enrolled.push(`${device.device_id}/${device.enrol_key}`);
      },
    },
  });
  if (!store.held.device) await tablet.setUp();
  await tablet.load();
  return { tablet, store, seen, known };
}
const tick = () => new Promise((resolve) => setTimeout(resolve, 5));
const verdict = (status: string, reason: string | null) => (events: Sent) => ({
  results: events.map(({ sequence, event_id }) => ({
    sequence,
    event_id,
    status,
    reason,
  })),
});

function shown(view: Partial<TabletView>, canSetUp = false, scans = false) {
  const page = createPage();
  const calls: string[] = [];
  const note = (name: string) => async (id?: unknown) => {
    calls.push(`${name}/${String(id ?? "")}`);
  };
  const strip = mountStrip(page.root as unknown as HTMLElement, {
    canSetUp,
    openScan: scans
      ? ({ session_id }) => calls.push(`scan/${session_id}`)
      : undefined,
    me: "avery",
    tablet: {
      setUp: note("setUp"),
      send: note("send"),
      dismiss: note("dismiss"),
      forgetUnreadable: note("forget"),
      view: () => ({
        enrolled: true,
        reached: true,
        waiting: [],
        attention: [],
        others: 0,
        otherReadings: 0,
        unreadable: 0,
        refused: null,
        device_id: "aaaa1111-2222",
        copied: null,
        complete: true,
        running: [],
        ...view,
      }),
    } as never,
  });
  const at = (selector: string) =>
    (page.root as unknown as FakeElement).querySelector(
      selector,
    ) as FakeElement | null;
  return { at, calls, strip, text: () => page.root.textContent ?? "" };
}

test("the copy is encrypted, survives a restart and is refreshed", async () => {
  const { tablet, store, seen } = await setup();
  await tablet.refresh();
  await tablet.refresh();
  assert.equal(seen.copies, 1);
  const raw = new TextDecoder().decode(store.held.copy!.data);
  assert.ok(!raw.includes("PAT-7") && !raw.includes("SERIAL-9"));
  const later = await setup(undefined, { store });
  assert.equal(later.tablet.view().running.length, 2);
  seen.time += 299_000;
  await tablet.refresh();
  assert.equal(seen.copies, 1);
  seen.time += 1_000;
  await tablet.refresh();
  assert.equal(seen.copies, 2);
});

test("an outage keeps the copy, and it is tried again soon", async () => {
  const { tablet, store, seen } = await setup();
  await tablet.refresh();
  seen.copy = () => {
    throw new TypeError("network");
  };
  await tablet.refresh(true);
  assert.equal(tablet.view().reached, false);
  assert.ok(store.held.copy);
  seen.time += 15_000;
  await tablet.refresh();
  assert.equal(seen.copies, 3);
});

test("a stopped tablet forgets its copy, and so does an old one", async () => {
  for (const status of [403, 404, 409]) {
    const { tablet, store, seen } = await setup();
    await tablet.refresh();
    seen.copy = () => {
      throw failure(status);
    };
    await tablet.refresh(true);
    assert.equal(store.held.copy, null);
    assert.equal(tablet.copy(), null);
  }
  const { tablet, store, seen } = await setup();
  await tablet.refresh();
  seen.time += 71 * 3_600_000;
  await tablet.load();
  assert.ok(tablet.copy());
  seen.time += 3_600_000;
  await tablet.load();
  assert.equal(tablet.copy(), null);
  assert.equal(store.held.copy, null);
});

test("what waits here is taken, although the copy does not know", async () => {
  const { tablet } = await setup();
  await tablet.refresh();
  await tablet.save("a", use("serial-9"));
  assert.deepEqual(
    tablet.copy()!.serials.map((one) => one.in_use),
    [true, false],
  );
  assert.deepEqual(
    tablet.view().running.map((one) => one.session_id),
    ["session-2"],
  );
});

test("the copy answers only when nobody else does", async () => {
  const { tablet } = await setup();
  const never = new AbortController().signal;
  const ask = (error: unknown, code = "SERIAL-10") =>
    readOrCopy(
      () => Promise.reject(error),
      (copy) => copy.serials.find((one) => one.serial === code),
      never,
    );
  useTablet(tablet);
  await assert.rejects(ask(new TypeError("network")), TypeError);
  await tablet.refresh();
  assert.equal((await ask(new TypeError("network"))).serial, "SERIAL-10");
  assert.equal((await ask(failure(503))).serial, "SERIAL-10");
  for (const status of [401, 403, 404])
    await assert.rejects(ask(failure(status)), { status });
  await assert.rejects(ask(new TypeError("network"), "OTHER"), {
    detail: { code: "not_on_tablet" },
  });
  const gone = AbortSignal.abort(new Error("closed"));
  await assert.rejects(
    readOrCopy(
      () => Promise.reject(new TypeError("network")),
      (copy) => copy,
      gone,
    ),
    TypeError,
  );
  useTablet(undefined);
});

test("scanning without a connection is offered to those who scan", () => {
  const running = COPY.sessions as TabletView["running"];
  const out = { reached: false, copied: COPY.taken_at, running };
  const nurse = shown(out, false, true);
  assert.ok(nurse.text().includes("patient PAT-7"));
  assert.ok(nurse.text().includes("by eye"));
  assert.ok(!nurse.text().includes("not complete"));
  (nurse.at('[data-scan-offline="B-2"]') as FakeElement).click();
  assert.deepEqual(nurse.calls, ["scan/session-2"]);
  assert.ok(nurse.at('[data-tablet-code="AAAA1111"]'));
  assert.ok(
    shown({ ...out, complete: false }, false, true)
      .text()
      .includes("not complete"),
  );
  assert.ok(
    shown({ reached: false }, false, true).at('[data-tablet="no-copy"]'),
  );
  for (const page of [
    shown(out),
    shown({ ...out, reached: true }, false, true),
  ])
    assert.ok(!page.text().includes("PAT-7"));
});

async function settledUse(status: string, reason: string | null) {
  const { tablet, seen, store } = await setup(verdict(status, reason));
  await tablet.refresh();
  await tablet.save("a", use());
  assert.equal(tablet.copy()!.serials[0]!.in_use, true);
  await tablet.send(true);
  const has = (some: typeof tablet) =>
    some.copy()!.serials.some((one) => one.serial === "SERIAL-9");
  assert.equal(has(tablet), false);
  // Also for whoever opens the tablet next.
  const next = await setup(undefined, { store });
  assert.equal(has(next.tablet), false);
  seen.time += 600_000;
  await tablet.refresh(true);
  assert.equal(has(tablet), true);
  return tablet;
}

test("a dialyzer is free again once its entry did not count", async () => {
  // The next list says so, and nothing before it.
  const tablet = await settledUse("contested", "serial_in_use");
  assert.equal(
    tablet.copy()!.serials.find((one) => one.serial === "SERIAL-9")!.in_use,
    false,
  );
});

test("a dialyzer whose use was settled needs a new list before another one", async () => {
  await settledUse("accepted", null);
});

test("what the server says about a dialyzer corrects the list", async () => {
  const { tablet, seen, store } = await setup();
  await tablet.refresh();
  const found = (some: typeof tablet, code: string) =>
    some.copy()!.serials.find((one) => one.serial === code);
  await tablet.learn("serial-9", {
    ...serial("SERIAL-9"),
    state: "EXHAUSTED",
  } as never);
  await tablet.learn("SERIAL-10", null);
  const next = await setup(undefined, { store });
  for (const some of [tablet, next.tablet]) {
    assert.equal(found(some, "SERIAL-9")!.state, "EXHAUSTED");
    assert.equal(found(some, "SERIAL-10"), undefined);
  }
  // A list that was asked for before that is older than what is known.
  let answer: (copy: unknown) => void = () => {};
  seen.copy = () => new Promise((resolve) => (answer = resolve));
  seen.time += 600_000;
  next.seen.copy = seen.copy;
  next.seen.time = seen.time;
  const asked = next.tablet.refresh(true);
  await tablet.learn("SERIAL-10", {
    ...serial("SERIAL-10"),
    in_use: true,
  } as never);
  await tick();
  assert.equal(next.seen.copies, 1);
  answer(COPY);
  await asked;
  assert.equal(found(next.tablet, "SERIAL-10")!.in_use, true);
  assert.equal(found(next.tablet, "SERIAL-9")!.state, undefined);
});

test("a use that did not count is not lost with the answer to it", async () => {
  let calls = 0;
  const found = await setup((events) => {
    // The server has decided, and keeps a receipt for that too.
    found.known.add("a");
    if (++calls === 1) throw new TypeError("network");
    return verdict("contested", "serial_in_use")(events);
  });
  await found.tablet.save("a", use());
  await found.tablet.send(true);
  const next = await setup(verdict("contested", "serial_in_use"), {
    store: found.store,
  });
  next.known.add("a");
  await next.tablet.send(true);
  const [kept] = next.tablet.view().attention;
  assert.deepEqual(
    [kept?.status, kept?.reason],
    ["contested", "serial_in_use"],
  );
});

test("two windows do not save one dialyzer for two sessions", async () => {
  const one = await setup();
  await one.tablet.refresh();
  const two = await setup(undefined, { store: one.store });
  const other = { ...use(), session_id: "session-2" } as EntryBody;
  const results = await Promise.allSettled([
    one.tablet.save("a", use()),
    two.tablet.save("b", other),
  ]);
  assert.deepEqual(results.map(({ status }) => status).sort(), [
    "fulfilled",
    "rejected",
  ]);
  const { reason } = results.find(
    (one) => one.status === "rejected",
  ) as PromiseRejectedResult;
  assert.equal(reason.status, 409);
  assert.equal(reason.detail.code, "serial_in_use");
  assert.equal(one.store.held.rows.length, 1);
});

test("two windows learn about two dialyzers, and forget neither", async () => {
  const one = await setup();
  await one.tablet.refresh();
  const two = await setup(undefined, { store: one.store });
  await Promise.all([
    one.tablet.learn("SERIAL-9", null),
    two.tablet.learn("SERIAL-10", null),
  ]);
  const next = await setup(undefined, { store: one.store });
  assert.deepEqual(next.tablet.copy()!.serials, []);
});

test("what another window learned since the look stops a recording here", async () => {
  const view = { ...serial("SERIAL-9"), version: 1, state: "AVAILABLE" };
  for (const act of [
    "used",
    "exhausted",
    "refreshed",
    "newer",
    "alike",
    "same",
  ]) {
    const one = await setup();
    await one.tablet.refresh();
    const two = await setup(undefined, { store: one.store });
    const seen = { view: view as never, at: two.tablet.mark() };
    two.seen.time = one.seen.time = START + 600_000;
    if (act === "used") await one.tablet.learn("SERIAL-9", null);
    if (act === "exhausted")
      await one.tablet.learn("SERIAL-9", {
        ...view,
        version: 2,
        state: "EXHAUSTED",
      } as never);
    if (act === "same") await one.tablet.learn("SERIAL-9", view as never);
    if (act === "refreshed") {
      one.seen.copy = () => ({ ...COPY, serials: [serial("SERIAL-10")] });
      await one.tablet.refresh(true);
    }
    if (act === "newer" || act === "alike") {
      // The new list has it, and says nothing about what happened before.
      const listed = act === "newer" ? { ...view, version: 2 } : view;
      await one.tablet.learn("SERIAL-9", null);
      one.seen.time += 600_000;
      one.seen.copy = () => ({ ...COPY, serials: [listed] });
      await one.tablet.refresh(true);
    }
    const save = two.tablet.save("a", use(), seen);
    const free = act === "same" || act === "alike";
    if (free) assert.equal(await save, true);
    else
      await assert.rejects(save, {
        status: 409,
        detail: { code: "serial_changed", fields: ["serial"] },
      });
    await two.tablet.load();
    assert.equal(two.tablet.changedHere(seen), !free, act);
  }
});

test("a list that cannot be corrected is not used any more", async () => {
  const { tablet, store, seen } = await setup();
  await tablet.refresh();
  const working = { ...store.copies };
  store.copies.keepFacts = store.copies.keepCopy = async (copy) => {
    if (copy) throw new Error("QuotaExceededError");
    await working.keepCopy(copy);
  };
  await tablet.learn("SERIAL-9", null);
  assert.equal(tablet.copy(), null);
  const next = await setup(undefined, { store });
  assert.equal(next.tablet.copy(), null);
  // Even if nothing at all can be written.
  Object.assign(store.copies, working);
  seen.time += 600_000;
  await tablet.refresh(true);
  assert.ok(tablet.copy());
  store.copies.keepCopy = store.copies.keepFacts = async () => {
    throw new Error("QuotaExceededError");
  };
  const looked = { view: serial("SERIAL-9") as never, at: tablet.mark() };
  seen.time += 1000;
  await tablet.learn("SERIAL-9", null);
  await tablet.load();
  assert.equal(tablet.copy(), null);
  // This window still knows that it changed.
  assert.equal(tablet.changedHere(looked), true);
});

test("a use from before this version is sent again, whatever its receipt says", async () => {
  const found = await setup(verdict("contested", "serial_in_use"));
  await found.tablet.save("a", use());
  // An entry of the last version does not say whether it ever went out.
  const { device, rows } = found.store.held;
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const data = await crypto.subtle.encrypt(
    {
      name: "AES-GCM",
      iv,
      additionalData: new TextEncoder().encode(`${device!.device_id}/a`),
    },
    device!.key,
    new TextEncoder().encode(
      JSON.stringify({
        recorded_by: "avery",
        saved_at: "2026-12-24T08:00:00Z",
        body: use(),
      }),
    ),
  );
  Object.assign(rows[0]!, { iv, data });
  found.known.add("a");
  await found.tablet.send(true);
  assert.equal(found.seen.sent.length, 1);
  assert.equal(found.tablet.view().attention[0]?.status, "contested");
});

test("another session on this tablet can have the dialyzer", async () => {
  const { tablet } = await setup();
  await tablet.save("a", use());
  assert.equal(tablet.takenHere("serial-9", "session-2"), true);
  assert.equal(tablet.takenHere("serial-9", "session-1"), false);
  assert.equal(tablet.takenHere("SERIAL-10", "session-2"), false);
});

test("a reading of anybody on this tablet has to be sent before a start", async () => {
  const { readingsWait, sendReadingsFirst } = await import("./offline.ts");
  assert.equal(readingsWait(), false);
  for (const [view, waits] of [
    [{ waiting: [], otherReadings: 0 }, false],
    [{ waiting: [], otherReadings: 1 }, true],
    [{ waiting: [{ body: { kind: "reading" } }], otherReadings: 0 }, true],
    [{ waiting: [{ body: { kind: "use" } }], otherReadings: 0 }, false],
    // Nobody can say what it was, so it can be a reading above the limit.
    [{ waiting: [], otherReadings: 0, unreadable: 1 }, true],
    [{ waiting: [], otherReadings: 0, uncounted: 1 }, true],
  ] as const) {
    let sent = 0;
    useTablet({
      load: async () => undefined,
      view: () => view,
      send: async () => {
        sent++;
      },
    } as never);
    assert.equal(readingsWait(), waits);
    if (waits)
      await assert.rejects(sendReadingsFirst(), {
        detail: { code: "readings_unsent" },
      });
    else await sendReadingsFirst();
    assert.equal(sent, waits ? 1 : 0);
  }
  useTablet(undefined);
});

test("the strip never says that the server lacks an entry", () => {
  // Its answer can be lost after the server saved it.
  const waiting = [{ event_id: "event-1", body: use(), saved_at: "" }];
  const { text } = shown({ waiting } as never);
  assert.doesNotMatch(text(), /Nobody else can see/);
  assert.match(text(), /as far as it knows/);
});

test("a person who saves nothing here still learns that a reading waits", async () => {
  const offline = await import("./offline.ts");
  let sent = 0;
  const view = { waiting: [], otherReadings: 1 };
  offline.watchReadings({
    load: async () => undefined,
    view: () => view,
    send: async () => void sent++,
  } as never);
  assert.equal(offline.readingsWait(), true);
  await assert.rejects(offline.sendReadingsFirst(), {
    detail: { code: "readings_unsent" },
  });
  // It is not theirs to send, and nothing of theirs is saved in it.
  assert.equal(sent, 0);
  await assert.rejects(
    offline.sendOrSave(
      "key",
      use(),
      () => Promise.reject(failure(503)),
      new AbortController().signal,
    ),
  );
  offline.watchReadings(undefined);
  assert.equal(offline.readingsWait(), false);
  // Nobody knows yet what is in a store that is still opening.
  offline.storeUnread(true);
  assert.equal(offline.readingsWait(), true);
  offline.storeUnread(false);
  assert.equal(offline.readingsWait(), false);
});

test("a reading that another page of this browser saved is seen before a start", async () => {
  const offline = await import("./offline.ts");
  const here = await setup();
  const there = await setup(undefined, { store: here.store });
  await there.tablet.save("a", reading());
  assert.equal(here.tablet.view().waiting.length, 0);
  offline.watchReadings(here.tablet);
  await assert.rejects(offline.sendReadingsFirst(), {
    detail: { code: "readings_unsent" },
  });
  // The author has it sent first, wherever it was saved.
  offline.watchReadings(undefined);
  useTablet(here.tablet);
  await offline.sendReadingsFirst();
  assert.equal(here.seen.sent.length, 1);
  // A store that no longer opens can hold one too.
  here.store.shelf.rows = async () => Promise.reject(new Error("closed"));
  assert.equal(offline.readingsWait(), false);
  await assert.rejects(offline.sendReadingsFirst(), {
    detail: { code: "readings_unsent" },
  });
  // The screens know it as well, until the store opens again.
  assert.equal(offline.readingsWait(), true);
  offline.storeUnread(false);
  useTablet(undefined);
});

test("a slow look into the store never hides what was saved since", async () => {
  const { tablet, store } = await setup();
  const { rows } = store.shelf;
  let go: () => void = () => {};
  const held = new Promise<void>((resolve) => (go = resolve));
  let slow: Promise<void> = Promise.resolve();
  await new Promise<void>((asked) => {
    store.shelf.rows = async () => {
      const found = await rows();
      asked();
      await held;
      return found;
    };
    slow = tablet.load();
  });
  store.shelf.rows = rows;
  await tablet.save("a", reading());
  go();
  await slow;
  assert.equal(tablet.view().waiting.length, 1);
});

test("an entry that cannot be read stops the water until a manager removes it", async () => {
  const { tablet, store } = await setup();
  for (const key of ["a", "b"]) await tablet.save(key, reading());
  const spoil = () =>
    store.held.rows.forEach((row) => (row.data = new ArrayBuffer(20)));
  spoil();
  await tablet.load();
  assert.equal(tablet.view().unreadable, 2);
  await tablet.save("c", reading());
  await tablet.forgetUnreadable();
  assert.equal(tablet.view().unreadable, 0);
  assert.equal(tablet.view().waiting.length, 1);
});

test("only a manager may remove what cannot be read", () => {
  for (const canSetUp of [false, true]) {
    const { at, calls } = shown({ unreadable: 1 }, canSetUp);
    assert.equal(at("[data-forget-unreadable]") !== null, canSetUp);
    at("[data-forget-unreadable]")?.click();
    assert.deepEqual(calls, canSetUp ? ["forget/"] : []);
  }
});

test("a browser that hides its storage can hide a reading", async () => {
  const { canStore, readingsWait, storeUnread } = await import("./offline.ts");
  // Another address is another store, and this one never kept anything.
  assert.equal(canStore({ isSecureContext: false }), false);
  assert.equal(readingsWait(), false);
  const navigator = { locks: {} };
  const good = { isSecureContext: true, indexedDB: {}, navigator };
  assert.equal(canStore(good), true);
  storeUnread(false);
  for (const page of [
    // Two windows could give one dialyzer to two patients.
    { isSecureContext: true, indexedDB: {}, navigator: {} },
    { isSecureContext: true },
    {
      isSecureContext: true,
      get indexedDB(): unknown {
        throw new Error("SecurityError");
      },
    },
  ]) {
    assert.throws(() => canStore(page));
    assert.equal(readingsWait(), true);
    storeUnread(false);
  }
});

test("a reading that the server did not count stops the water until its author has dealt with it", async () => {
  const { store, tablet } = await setup(verdict("quarantined", "clock_ahead"));
  await tablet.save("a", reading());
  await tablet.save("u", use());
  await tablet.send(true);
  const other = await setup(undefined, { store, me: "blair" });
  for (const one of [tablet, other.tablet]) {
    assert.equal(one.view().uncounted, 1);
    useTablet(one);
    const { readingsWait } = await import("./offline.ts");
    assert.equal(readingsWait(), true);
  }
  await tablet.dismiss("a");
  assert.equal(tablet.view().uncounted, 0);
  // Received, and only its contradiction is still open.
  await tablet.save("c", reading());
  await store.shelf.settle("c", "contested", "");
  await tablet.load();
  assert.equal(tablet.view().uncounted, 0);
  useTablet(undefined);
  const { text } = shown({
    attention: [
      {
        event_id: "a",
        status: "quarantined",
        reason: "clock_ahead",
        recorded_by: "avery",
        saved_at: "",
        body: reading(),
      },
    ],
  } as never);
  assert.match(text(), /Read the meter again/);
});

test("a store that did not open is not trusted because another page used it", async () => {
  const offline = await import("./offline.ts");
  const { tablet, store } = await setup();
  offline.storeUnread(true);
  await offline.lookIntoStore();
  assert.equal(offline.readingsWait(), true);
  // As soon as a start can ask it, a look that succeeds is enough.
  offline.watchReadings(tablet);
  await offline.lookIntoStore();
  assert.equal(offline.readingsWait(), false);
  const { rows } = store.shelf;
  store.shelf.rows = async () => Promise.reject(new Error("closed"));
  let heard = 0;
  const stop = offline.watchTablet(() => heard++);
  await offline.lookIntoStore();
  stop();
  assert.deepEqual([offline.readingsWait(), heard], [true, 1]);
  store.shelf.rows = rows;
  await offline.lookIntoStore();
  assert.equal(offline.readingsWait(), false);
  offline.watchReadings(undefined);
});

test("an older look never clears what a newer one could not read", async () => {
  const offline = await import("./offline.ts");
  const looks: { yes: () => void; no: () => void }[] = [];
  offline.watchReadings({
    load: () =>
      new Promise<void>((yes, fail) =>
        looks.push({ yes, no: () => fail(new Error("closed")) }),
      ),
    view: () => ({ waiting: [], otherReadings: 0 }),
  } as never);
  const start = offline.sendReadingsFirst();
  const newer = offline.lookIntoStore();
  looks[1]!.no();
  await newer;
  looks[0]!.yes();
  await assert.rejects(start, { detail: { code: "readings_unsent" } });
  assert.equal(offline.readingsWait(), true);
  const later = offline.lookIntoStore();
  looks[2]!.yes();
  await later;
  assert.equal(offline.readingsWait(), false);
  offline.watchReadings(undefined);
});

test("a start waits for a newer look, because it can know more", async () => {
  const offline = await import("./offline.ts");
  const looks: (() => void)[] = [];
  let otherReadings = 0;
  offline.watchReadings({
    load: () => new Promise<void>((yes) => looks.push(yes)),
    view: () => ({ waiting: [], otherReadings }),
  } as never);
  let allowed = false;
  const start = offline.sendReadingsFirst().then(() => (allowed = true));
  // Another page has just saved a reading.
  void offline.lookIntoStore();
  looks[0]!();
  await new Promise((resolve) => setTimeout(resolve));
  assert.equal(allowed, false);
  otherReadings = 1;
  looks[1]!();
  await assert.rejects(start, { detail: { code: "readings_unsent" } });
  offline.watchReadings(undefined);
});

test("a start looks once more after it sent what waited", async () => {
  const offline = await import("./offline.ts");
  const { tablet, store } = await setup();
  const { load } = tablet;
  let sent = false;
  useTablet({
    ...tablet,
    send: async () => {
      await tablet.send(true);
      sent = true;
    },
    load: async () => {
      // Another page saves one while the first is sent.
      if (sent) {
        sent = false;
        const there = await setup(undefined, { store });
        await there.tablet.save("b", reading());
      }
      await load();
    },
  });
  await tablet.save("a", reading());
  await assert.rejects(offline.sendReadingsFirst(), {
    detail: { code: "readings_unsent" },
  });
  useTablet(undefined);
});

test("a use that this tablet cannot save may still have arrived", async () => {
  const offline = await import("./offline.ts");
  const { formatStockError } = await import("../scan/contract.ts");
  const { tablet } = await setup();
  await tablet.save("a", use());
  useTablet(tablet);
  const other = { ...use(), session_id: "session-2" } as EntryBody;
  await assert.rejects(
    offline.sendOrSave(
      "b",
      other,
      () => Promise.reject(new TypeError("network")),
      new AbortController().signal,
    ),
    (error: unknown) => {
      // It is not the server that refused it.
      assert.equal((error as { status?: unknown }).status, undefined);
      const { retryable, message } = formatStockError(error);
      assert.equal(retryable, "same_key");
      assert.match(message, /not saved on this tablet/);
      return true;
    },
  );
  useTablet(undefined);
});

test("what is learned before the first list came is not forgotten", async () => {
  for (const here of [true, false]) {
    const one = await setup();
    const two = here ? one : await setup(undefined, { store: one.store });
    let answer: (copy: unknown) => void = () => {};
    one.seen.copy = () => new Promise((resolve) => (answer = resolve));
    const asked = one.tablet.refresh();
    await tick();
    await two.tablet.learn("SERIAL-9", {
      ...serial("SERIAL-9"),
      state: "EXHAUSTED",
    } as never);
    // It is no list yet.
    assert.equal(two.tablet.copy(), null);
    answer(COPY);
    await asked;
    const found = one.tablet
      .copy()!
      .serials.filter((one) => one.serial === "SERIAL-9");
    assert.deepEqual(
      found.map(({ state }) => state),
      ["EXHAUSTED"],
    );
  }
});

test("a list that cannot be read for a correction is not used any more", async () => {
  const { tablet, store } = await setup();
  await tablet.refresh();
  store.copies.copy = async () => {
    throw new Error("UnknownError");
  };
  const { mark } = tablet;
  const seen = { view: serial("SERIAL-10") as never, at: mark() };
  await tablet.learn("SERIAL-9", null);
  assert.equal(tablet.copy(), null);
  // What other windows wrote there is not known, so each look has to be repeated.
  assert.equal(tablet.changedHere(seen), true);
  assert.equal(tablet.changedHere({ ...seen, at: mark() }), false);
});

const exhausted = { ...serial("SERIAL-9"), version: 2, state: "EXHAUSTED" };
const available = { ...serial("SERIAL-9"), version: 1, state: "AVAILABLE" };
const listed = (tablet: Awaited<ReturnType<typeof setup>>["tablet"]) =>
  tablet.copy()!.serials.filter((one) => one.serial === "SERIAL-9");

test("a slow answer never undoes what another window learned meanwhile", async () => {
  for (const act of ["used", "exhausted", "refreshed"]) {
    const one = await setup();
    await one.tablet.refresh();
    const two = await setup(undefined, { store: one.store });
    // Asked now, and answered last.
    const at = one.tablet.mark();
    if (act === "used") await two.tablet.learn("SERIAL-9", null);
    if (act === "exhausted")
      await two.tablet.learn("SERIAL-9", exhausted as never);
    if (act === "refreshed") {
      two.seen.copy = () => ({ ...COPY, serials: [] });
      await two.tablet.refresh(true);
    }
    // The clock of a tablet can be set back.
    one.seen.time = START + (act === "used" ? 600_000 : -600_000);
    await one.tablet.learn("SERIAL-9", available as never, at);
    assert.deepEqual(listed(one.tablet), [], act);
    const seen = { view: available as never, at };
    await assert.rejects(one.tablet.save("a", use(), seen), { status: 409 });
    // Another look settles it.
    const again = one.tablet.mark();
    await one.tablet.learn("SERIAL-9", available as never, again);
    assert.equal(listed(one.tablet).length, 1);
    const now = { view: available as never, at: again };
    assert.equal(await one.tablet.save("a", use(), now), true);
  }
});

test("of two lists that were asked for at the same time, the newer one stays", async () => {
  const one = await setup();
  await one.tablet.refresh();
  const two = await setup(undefined, { store: one.store });
  let answer: (copy: unknown) => void = () => {};
  one.seen.copy = () => new Promise((resolve) => (answer = resolve));
  const asked = one.tablet.refresh(true);
  await tick();
  two.seen.copy = () => ({
    ...COPY,
    taken_at: "2026-12-24T08:01:00Z",
    serials: [],
  });
  await two.tablet.refresh(true);
  answer(COPY);
  await asked;
  assert.deepEqual(one.tablet.copy()!.serials, []);
  // A list that was asked for later counts, whatever the clock of the server says.
  one.seen.copy = () => COPY;
  await one.tablet.refresh(true);
  assert.equal(one.tablet.copy()!.serials.length, 2);
});

test("a look into an old copy is as old as that copy", async () => {
  const one = await setup();
  await one.tablet.refresh();
  const two = await setup(undefined, { store: one.store });
  one.seen.time = two.seen.time = START + 600_000;
  await one.tablet.learn("SERIAL-9", null);
  // The second window did not hear of it yet.
  const [view] = listed(two.tablet);
  const seen = { view: view!, at: two.tablet.mark() };
  await assert.rejects(two.tablet.save("a", use(), seen), {
    detail: { code: "serial_changed", fields: ["serial"] },
  });
});

test("a full storage does not hide from another window that a dialyzer changed", async () => {
  for (const marked of [false, true]) {
    const one = await setup();
    await one.tablet.refresh();
    if (marked)
      await one.tablet.reserveEnd("session-2", "2026-12-24T07:30:00Z", "end-2");
    const two = await setup(undefined, { store: one.store });
    const seen = { view: available as never, at: two.tablet.mark() };
    const working = { ...one.store.copies };
    // Something can still be deleted.
    one.store.copies.keepFacts = async () => {
      throw new Error("QuotaExceededError");
    };
    await one.tablet.learn("SERIAL-9", null);
    Object.assign(one.store.copies, working);
    assert.equal(one.tablet.copy(), null);
    await assert.rejects(two.tablet.save("a", use(), seen), { status: 409 });
    const next = await setup(undefined, { store: one.store });
    assert.equal(next.tablet.copy(), null);
    // What another window saved before is still there.
    const end = next.tablet.timesOf("session-2").end;
    assert.equal(end, marked ? "2026-12-24T07:30:00Z" : null);
  }
});

test("a treatment gets one dialyzer on this tablet", async () => {
  const one = await setup();
  await one.tablet.refresh();
  const two = await setup(undefined, { store: one.store });
  const taken = {
    status: 409,
    detail: { code: "use_already_recorded", fields: ["serial"] },
  };
  await one.tablet.save("a", use());
  await assert.rejects(two.tablet.save("b", use("SERIAL-10")), taken);
  // The same entry once more is no second one.
  assert.equal(await two.tablet.save("a", use()), true);
  await one.tablet.send(true);
  assert.deepEqual(one.store.held.rows, []);
  await assert.rejects(two.tablet.save("b", use("SERIAL-10")), taken);
  assert.deepEqual(
    two.tablet.view().running.map(({ session_id }) => session_id),
    ["session-2"],
  );
  // The next list says so by itself.
  one.seen.copy = () => ({
    ...COPY,
    sessions: COPY.sessions.slice(1),
    scanned: COPY.sessions.slice(0, 1),
  });
  await one.tablet.refresh(true);
  await assert.rejects(two.tablet.save("b", use("SERIAL-10")), taken);
});

test("what the server has on record for a treatment is known here", async () => {
  const one = await setup();
  let answer: (copy: unknown) => void = () => {};
  one.seen.copy = () => new Promise((resolve) => (answer = resolve));
  const asked = one.tablet.refresh();
  await tick();
  await one.tablet.recorded("session-1");
  answer(COPY);
  await asked;
  const refused = one.tablet.save("a", use());
  await assert.rejects(refused, { status: 409 });
  // Its end can still be entered.
  assert.equal(one.tablet.view().open!.length, 2);
});

test("a list never gets a dialyzer back from an older look", async () => {
  const { tablet, seen } = await setup();
  let answer: (copy: unknown) => void = () => {};
  seen.copy = () => new Promise((resolve) => (answer = resolve));
  const asked = tablet.refresh();
  await tick();
  // It was free then, and the list was made after its last use.
  const at = tablet.mark();
  await tablet.learn("SERIAL-9", available as never, at);
  answer({ ...COPY, serials: [serial("SERIAL-10")] });
  await asked;
  assert.deepEqual(listed(tablet), []);
  assert.equal(tablet.changedHere({ view: available as never, at }), true);
});

test("a list that is not whole does not undo a stop", async () => {
  const one = await setup();
  await one.tablet.refresh();
  const two = await setup(undefined, { store: one.store });
  const seen = { view: available as never, at: two.tablet.mark() };
  await one.tablet.learn("SERIAL-9", exhausted as never);
  one.seen.copy = () => ({
    ...COPY,
    complete: false,
    serials: [serial("SERIAL-10")],
  });
  for (let n = 0; n < 2; n++) await one.tablet.refresh(true);
  await assert.rejects(two.tablet.save("a", use(), seen), { status: 409 });
  // If the list has it, the list counts.
  one.seen.copy = () => ({ ...COPY, complete: false, serials: [available] });
  await one.tablet.refresh(true);
  assert.equal(await two.tablet.save("a", use(), seen), true);
});

test("a use after the end that another window entered is not saved", async () => {
  const one = await setup();
  await one.tablet.refresh();
  const two = await setup(undefined, { store: one.store });
  const finish = {
    kind: "finish",
    session_id: "session-1",
    version: 2,
    request: { occurred_at: "2026-12-24T07:30:00Z", outcome: "completed" },
  } as EntryBody;
  await one.tablet.save("end", finish);
  await assert.rejects(two.tablet.save("a", use()), {
    detail: { code: "after_session_end", fields: ["serial"] },
  });
  const earlier = use();
  (earlier as { request: { occurred_at: string } }).request.occurred_at =
    "2026-12-24T07:30:00Z";
  // Another window can enter a later end. The server takes the one that was first.
  const later = {
    ...finish,
    request: { occurred_at: "2026-12-24T09:00:00Z", outcome: "completed" },
  } as EntryBody;
  await two.tablet.save("later", later);
  await assert.rejects(two.tablet.save("a", use()), { status: 409 });
  assert.equal(await two.tablet.save("a", earlier), true);
});

test("the dialyzer that is on record for a treatment is not free here", async () => {
  const { tablet, seen } = await setup();
  const with_uses = (uses: number) => () => ({
    ...COPY,
    serials: COPY.serials.map((one) => ({ ...one, uses })),
  });
  seen.copy = with_uses(1);
  await tablet.refresh();
  const first = { serial: "SERIAL-9", use_no: 2 };
  await tablet.recorded("session-1", [first]);
  assert.deepEqual(listed(tablet), []);
  // Another one was recorded instead since.
  await tablet.recorded("session-1", [
    first,
    { serial: "SERIAL-10", use_no: 2 },
  ]);
  assert.deepEqual(tablet.copy()!.serials, []);
  // After a treatment it can be free again. That list knows of its use.
  seen.copy = with_uses(2);
  await tablet.refresh(true);
  await tablet.recorded("session-1", [first]);
  assert.equal(tablet.copy()!.serials.length, 2);
});

test("the day of the centre comes from the copy", async () => {
  const { tablet, seen } = await setup();
  assert.equal(tablet.dayOf("2026-11-30T19:00:00Z"), null);
  seen.copy = () => ({ ...COPY, timezone: "Asia/Kolkata" });
  await tablet.refresh();
  assert.equal(tablet.dayOf("2026-11-30T19:00:00Z"), "2026-12-01");
  assert.equal(tablet.dayOf("2026-11-30T18:00:00Z"), "2026-11-30");
});

test("the end of a treatment waits until a use is saved", async () => {
  const one = await setup();
  await one.tablet.refresh();
  const two = await setup(undefined, { store: one.store });
  const finish = {
    kind: "finish",
    session_id: "session-1",
    version: 2,
    request: { occurred_at: "2026-12-24T08:30:00Z", outcome: "completed" },
  } as EntryBody;
  const { add } = one.store.shelf;
  let go: () => void = () => {};
  const held = new Promise<void>((resolve) => (go = resolve));
  one.store.shelf.add = async (row) => {
    if (row.event_id === "a") await held;
    await add(row);
  };
  const saving = one.tablet.save("a", use());
  await tick();
  const ending = two.tablet.save("end", finish);
  await tick();
  go();
  await Promise.all([saving, ending]);
  assert.deepEqual(
    one.store.held.rows.map(({ event_id }) => event_id),
    ["a", "end"],
  );
});

test("nothing that expired is saved here, whatever this tablet knows", async () => {
  for (const [timezone, until, saved] of [
    ["Asia/Kolkata", "2026-12-24", true],
    ["Asia/Kolkata", "2026-12-23", false],
    // A list from before this version does not name the zone. Somewhere it is later.
    [undefined, "2026-12-24", true],
    [undefined, "2026-12-23", false],
    ["Asia/Kolkata", null, true],
  ] as const) {
    const { tablet, seen } = await setup();
    seen.copy = () => ({ ...COPY, ...(timezone && { timezone }) });
    await tablet.refresh();
    const at = tablet.mark();
    const view = listed(tablet)[0]!;
    const save = tablet.save("a", use(), { view, at }, until);
    if (saved) assert.equal(await save, true);
    else
      await assert.rejects(save, {
        detail: { code: "lot_expired", fields: ["serial"] },
      });
  }
  const { tablet, seen } = await setup();
  seen.copy = () => COPY;
  await tablet.refresh();
  const late = use();
  (late as { request: { occurred_at: string } }).request.occurred_at =
    "2026-12-24T19:00:00Z";
  await assert.rejects(tablet.save("a", late, undefined, "2026-12-24"));
});

test("whose treatment it is comes from the copy", async () => {
  const { tablet, seen } = await setup();
  const [one, two] = COPY.sessions;
  seen.copy = () => ({
    ...COPY,
    sessions: [{ ...one, patient_id: "patient-1" }],
    scanned: [{ ...two, patient_id: "patient-2" }],
  });
  await tablet.refresh();
  assert.equal(tablet.patientOf("session-1"), "patient-1");
  assert.equal(tablet.patientOf("session-2"), "patient-2");
  assert.equal(tablet.patientOf("session-3"), null);
});

const BOOKED = {
  ...COPY.sessions[0]!,
  session_id: "booked-1",
  shift_code: "S1",
};
const paper = (): EntryBody =>
  ({
    kind: "paper",
    session_id: "booked-1",
    request: {
      paper_ref: "P-1",
      station_id: "station-1",
      started_at: "2026-12-24T07:00:00Z",
      ended_at: "2026-12-24T09:00:00Z",
      outcome: "completed",
    },
  }) as EntryBody;
const usedAt = (session_id: string, occurred_at: string): EntryBody => {
  const body = use() as Extract<EntryBody, { kind: "use" }>;
  return { ...body, session_id, request: { ...body.request, occurred_at } };
};

test("a use before the start of its treatment is not saved", async () => {
  const early = { detail: { code: "reversed_times", fields: ["serial"] } };
  const { tablet, seen } = await setup();
  seen.copy = () => ({
    ...COPY,
    booked: [BOOKED],
    sessions: [{ ...COPY.sessions[0], started_at: "2026-12-24T07:30:00Z" }],
  });
  await tablet.refresh();
  await tablet.save("paper", paper());
  const before = usedAt("booked-1", "2026-12-24T06:45:00Z");
  await assert.rejects(tablet.save("a", before), early);
  assert.deepEqual(tablet.timesOf("booked-1"), {
    start: "2026-12-24T07:00:00Z",
    end: "2026-12-24T09:00:00Z",
  });
  const running = usedAt("session-1", "2026-12-24T07:15:00Z");
  await assert.rejects(tablet.save("a", running), early);
  assert.equal(await tablet.save("a", use()), true);
});

test("a use waits until the treatment that somebody else entered was sent", async () => {
  const store = memory();
  const alice = await setup(undefined, { store, me: "alice" });
  alice.seen.copy = () => ({ ...COPY, booked: [BOOKED] });
  await alice.tablet.refresh();
  await alice.tablet.save("paper", paper());
  const bob = await setup(undefined, { store, me: "bob" });
  await bob.tablet.save("a", usedAt("booked-1", "2026-12-24T07:15:00Z"));
  await bob.tablet.save("b", {
    ...use("SERIAL-10"),
    session_id: "session-2",
  } as EntryBody);
  await bob.tablet.send(true);
  assert.deepEqual(
    bob.seen.sent.flat().map(({ event_id }) => event_id),
    ["b"],
  );
  assert.equal(bob.tablet.view().waiting.length, 1);
  await store.shelf.settle("paper", "accepted", new Date(START).toISOString());
  await bob.tablet.send(true);
  assert.deepEqual(
    bob.seen.sent.flat().map(({ event_id }) => event_id),
    ["b", "a"],
  );
});

test("what the server said about a treatment is known without it", async () => {
  const { tablet, seen, store } = await setup();
  await tablet.refresh();
  const told = {
    session_id: "session-1",
    started_at: "2026-12-24T07:00:00Z",
    ended_at: null as string | null,
  };
  await tablet.told([told]);
  assert.equal(tablet.endedHere("session-1"), false);
  const { facts } = store.held;
  await tablet.told([told]);
  assert.equal(store.held.facts, facts, "nothing new was written");
  await tablet.told([{ ...told, ended_at: "2026-12-24T07:30:00Z" }]);
  // A slow answer from before the end does not open it again.
  await tablet.told([told]);
  const next = await setup(undefined, { store });
  for (const one of [tablet, next.tablet]) {
    assert.equal(one.endedHere("session-1"), true);
    assert.deepEqual(
      one.view().open!.map(({ session_id }) => session_id),
      ["session-2"],
    );
    await assert.rejects(one.save("a", use()), {
      detail: { code: "after_session_end", fields: ["serial"] },
    });
  }
  // A list from before can still come, and later lists do not have it any more.
  await tablet.refresh(true);
  assert.equal(tablet.endedHere("session-1"), true);
  seen.copy = () => ({ ...COPY, sessions: COPY.sessions.slice(1) });
  await tablet.refresh(true);
  await assert.rejects(tablet.save("a", use()), { status: 409 });
});

test("a treatment does not end before a use that waits here", async () => {
  const one = await setup();
  await one.tablet.refresh();
  const two = await setup(undefined, { store: one.store, me: "blair" });
  await one.tablet.save("a", use());
  const finish = (occurred_at: string) =>
    ({
      kind: "finish",
      session_id: "session-1",
      version: 2,
      request: { occurred_at, outcome: "completed" },
    }) as EntryBody;
  const early = finish("2026-12-24T07:45:00Z");
  await assert.rejects(two.tablet.save("end", early), {
    status: 409,
    detail: { code: "use_after_end", fields: ["occurred_at"] },
  });
  const online = two.tablet.reserveEnd(
    "session-1",
    "2026-12-24T07:45:00Z",
    "end-1",
  );
  await assert.rejects(online, {
    detail: { code: "use_after_end", fields: ["occurred_at"] },
  });
  await two.tablet.reserveEnd("session-2", "2026-12-24T07:45:00Z", "end-2");
  assert.equal(
    await two.tablet.save("end", finish("2026-12-24T08:30:00Z")),
    true,
  );
});

test("an end that goes out stops a later use in every window", async () => {
  const one = await setup();
  await one.tablet.refresh();
  const two = await setup(undefined, { store: one.store });
  await one.tablet.reserveEnd("session-1", "2026-12-24T07:30:00Z", "end-1");
  await assert.rejects(two.tablet.save("a", use()), {
    detail: { code: "after_session_end", fields: ["serial"] },
  });
  // It can still arrive after an answer that does not have it, however late that is.
  const running = { session_id: "session-1", ended_at: null };
  two.seen.time = one.seen.time = START + 6 * 3_600_000;
  await two.tablet.told([running]);
  await two.tablet.refresh(true);
  assert.equal(two.tablet.timesOf("session-1").end, "2026-12-24T07:30:00Z");
  assert.equal(two.tablet.endedHere("session-1"), true);
  // It can still be ended without the server, as long as nobody knows.
  assert.equal(two.tablet.view().open!.length, 2);
  // Only the refusal of that same end opens it.
  await two.tablet.endRefused("session-1", "end-0");
  assert.equal(two.tablet.endedHere("session-1"), true);
  await one.tablet.endRefused("session-1", "end-1");
  await two.tablet.load();
  assert.equal(two.tablet.timesOf("session-1").end, null);
  assert.equal(await two.tablet.save("a", use()), true);
});

test("an end that nobody confirmed never hides one that the server gave", async () => {
  const { tablet } = await setup();
  await tablet.refresh();
  const end = { session_id: "session-1", ended_at: "2026-12-24T07:30:00Z" };
  await tablet.told([end]);
  await tablet.reserveEnd("session-1", "2026-12-24T09:00:00Z", "end-1");
  // The answer to the start comes last.
  const start = "2026-12-24T07:00:00Z";
  const began = { session_id: "session-1", started_at: start, ended_at: null };
  await tablet.told([began]);
  assert.deepEqual(tablet.timesOf("session-1"), { start, end: end.ended_at });
  // Of two that went out, the earlier one counts until the server says it.
  await tablet.reserveEnd("session-2", "2026-12-24T09:00:00Z", "end-2");
  await tablet.reserveEnd("session-2", "2026-12-24T09:30:00Z", "end-3");
  assert.equal(tablet.timesOf("session-2").end, "2026-12-24T09:00:00Z");
  await tablet.told([
    { session_id: "session-2", ended_at: "2026-12-24T09:30:00Z" },
  ]);
  assert.equal(tablet.timesOf("session-2").end, "2026-12-24T09:30:00Z");
});

test("nothing ends while nobody can see what waits here", async () => {
  const offline = await import("./offline.ts");
  const unread = (error: unknown): boolean => {
    const { status, detail } = error as {
      status: number;
      detail: { code: string };
    };
    return status === 409 && detail.code === "store_unread";
  };
  const { tablet, store } = await setup();
  useTablet(tablet);
  const end = () =>
    offline.reserveEnd("session-1", "2026-12-24T07:45:00Z", "end-1");
  await end();
  offline.storeUnread(true);
  await assert.rejects(end(), unread);
  offline.storeUnread(false);
  // It could not be written, so another window would not know of it.
  const working = { ...store.copies };
  store.copies.keepCopy = store.copies.keepFacts = async () => {
    throw new Error("UnknownError");
  };
  await assert.rejects(end(), unread);
  Object.assign(store.copies, working);
  await end();
  // One entry cannot be read, and it can be a use.
  await tablet.save("a", reading());
  const { data } = store.held.rows[0]!;
  store.held.rows[0]!.data = new ArrayBuffer(8);
  await assert.rejects(end(), unread);
  const finish = {
    kind: "finish",
    session_id: "session-1",
    version: 2,
    request: { occurred_at: "2026-12-24T07:45:00Z", outcome: "completed" },
  } as EntryBody;
  await assert.rejects(tablet.save("end", finish), unread);
  store.held.rows[0]!.data = data;
  await end();
  store.shelf.rows = async () => {
    throw new Error("UnknownError");
  };
  await assert.rejects(end(), unread);
  useTablet(undefined);
  await end();
});

test("a treatment keeps its dialyzer after a list that does not have it any more", async () => {
  const { tablet, seen } = await setup();
  await tablet.refresh();
  await tablet.recorded("session-1");
  seen.copy = () => ({ ...COPY, sessions: COPY.sessions.slice(1) });
  await tablet.refresh(true);
  await assert.rejects(tablet.save("a", use()), {
    detail: { code: "use_already_recorded", fields: ["serial"] },
  });
});

test("a treatment keeps a dialyzer that only the list named", async () => {
  const { tablet, seen } = await setup();
  const [first, ...others] = COPY.sessions;
  seen.copy = () => ({ ...COPY, sessions: others, scanned: [first] });
  await tablet.refresh();
  // Somebody has its form open since before. The server says so, too.
  await tablet.recorded("session-1");
  await tablet.told([
    { session_id: "session-1", ended_at: "2026-12-24T09:00:00Z" },
  ]);
  seen.copy = () => ({ ...COPY, sessions: others });
  for (let time = 0; time < 2; time++) {
    await tablet.refresh(true);
    await assert.rejects(tablet.save("a", use()), {
      detail: { code: "use_already_recorded", fields: ["serial"] },
    });
  }
});

test("a window that could not write keeps what another one saved since", async () => {
  const one = await setup();
  await one.tablet.refresh();
  const two = await setup(undefined, { store: one.store });
  const working = { ...one.store.copies };
  one.store.copies.keepCopy = one.store.copies.keepFacts = async () => {
    throw new Error("QuotaExceededError");
  };
  await one.tablet.learn("SERIAL-9", null);
  await one.tablet.recorded("session-2");
  Object.assign(one.store.copies, working);
  await two.tablet.reserveEnd("session-1", "2026-12-24T07:30:00Z", "end-1");
  await one.tablet.learn("SERIAL-10", null);
  const next = await setup(undefined, { store: one.store });
  for (const { tablet } of [one, two, next]) {
    await assert.rejects(tablet.save("a", use()), {
      detail: { code: "after_session_end", fields: ["serial"] },
    });
    const other = { ...use(), session_id: "session-2" } as EntryBody;
    await assert.rejects(tablet.save("b", other), {
      detail: { code: "use_already_recorded", fields: ["serial"] },
    });
  }
  // The end went out and was refused, and that is not forgotten either.
  one.store.copies.keepCopy = one.store.copies.keepFacts = async () => {
    throw new Error("QuotaExceededError");
  };
  await two.tablet.endRefused("session-1", "end-1");
  assert.equal(two.tablet.timesOf("session-1").end, null);
  Object.assign(one.store.copies, working);
  await two.tablet.learn("SERIAL-9", null);
  await one.tablet.load();
  assert.equal(one.tablet.timesOf("session-1").end, null);
});

test("an end that could not be reserved does not go out, and stops nothing", async () => {
  const { tablet, store } = await setup();
  await tablet.refresh();
  const working = { ...store.copies };
  store.copies.keepCopy = store.copies.keepFacts = async () => {
    throw new Error("QuotaExceededError");
  };
  await assert.rejects(
    tablet.reserveEnd("session-1", "2026-12-24T07:30:00Z", "end-1"),
    { detail: { code: "store_unread", fields: ["serial"] } },
  );
  Object.assign(store.copies, working);
  assert.equal(await tablet.save("a", use()), true);
});

test("an end that was sent outlives the list, whatever the clock says", async () => {
  const { tablet, seen, store } = await setup();
  await tablet.refresh();
  await tablet.recorded("session-2");
  const looked = { view: serial("SERIAL-9") as never, at: tablet.mark() };
  seen.time += 72 * 3_600_000 - 60_000;
  await tablet.reserveEnd("session-1", "2026-12-24T07:30:00Z", "end-1");
  for (const jump of [60_000, 90 * 24 * 3_600_000]) {
    seen.time += jump;
    await tablet.load();
    assert.equal(tablet.copy(), null);
    // Nothing that names a patient or a dialyzer stays.
    const next = await setup(undefined, { store });
    assert.equal(next.tablet.copy(), null);
    assert.equal(next.tablet.changedHere(looked), true);
    await tablet.refresh(true);
    await assert.rejects(tablet.save("a", use()), {
      detail: { code: "after_session_end", fields: ["serial"] },
    });
    const other = { ...use(), session_id: "session-2" } as EntryBody;
    await assert.rejects(tablet.save("b", other), {
      detail: { code: "use_already_recorded", fields: ["serial"] },
    });
  }
  // Nor does a refused look end it.
  seen.copy = () => {
    throw failure(403);
  };
  await tablet.refresh(true);
  assert.equal(tablet.copy(), null);
  assert.equal(tablet.timesOf("session-1").end, "2026-12-24T07:30:00Z");
});

test("a use that arrived online after all is on record", async () => {
  // The server knows that the first request was this very use.
  const { tablet } = await setup(verdict("accepted", null));
  await tablet.refresh();
  await tablet.save("a", use());
  await tablet.send(true);
  assert.deepEqual(tablet.view().waiting, []);
  assert.deepEqual(tablet.view().attention, []);
  await assert.rejects(tablet.save("b", use("SERIAL-10")), {
    detail: { code: "use_already_recorded", fields: ["serial"] },
  });
});

test("a list that comes after the tablet was stopped is not kept", async () => {
  const one = await setup();
  await one.tablet.refresh();
  const two = await setup(undefined, { store: one.store });
  let answer: (copy: unknown) => void = () => undefined;
  one.seen.copy = () => new Promise((resolve) => (answer = resolve));
  const asked = one.tablet.refresh(true);
  await tick();
  two.seen.copy = () => {
    throw failure(403);
  };
  await two.tablet.refresh(true);
  answer(COPY);
  await asked;
  assert.equal(one.store.held.copy, null);
  assert.equal(one.tablet.copy(), null);
  // One that somebody asks for later counts.
  one.seen.copy = () => COPY;
  await one.tablet.refresh(true);
  assert.ok(one.tablet.copy());
});

test("whoever clears what cannot be read keeps an end that was sent", async () => {
  const { tablet, store } = await setup();
  await tablet.refresh();
  await tablet.save("a", reading());
  await tablet.reserveEnd("session-1", "2026-12-24T07:30:00Z", "end-1");
  store.held.rows[0]!.data = new ArrayBuffer(8);
  await tablet.load();
  await tablet.forgetUnreadable();
  assert.equal(tablet.copy(), null);
  await tablet.refresh(true);
  await assert.rejects(tablet.save("b", use()), {
    detail: { code: "after_session_end", fields: ["serial"] },
  });
});

test("a look in the background never undoes an end that is just reserved", async () => {
  const { tablet, store } = await setup();
  const { facts, keepCopy } = store.copies;
  let slow: Promise<void> | undefined;
  // There is no list yet, so it is removed once more before the end is written.
  store.copies.keepCopy = async (copy) => {
    slow ??= tablet.load();
    await tick();
    await keepCopy(copy);
  };
  store.copies.facts = async () => {
    const found = await facts();
    if (slow) await tick();
    return found;
  };
  await tablet.reserveEnd("session-1", "2026-12-24T07:30:00Z", "end-1");
  await slow;
  const other = await setup(undefined, { store });
  for (const one of [tablet, other.tablet])
    assert.equal(one.timesOf("session-1").end, "2026-12-24T07:30:00Z");
});

test("a tablet that was stopped forgets the list with the first answer that says so", async () => {
  const refused = [
    verdict("quarantined", "device_revoked"),
    ...[403, 404, 409].map((status) => () => {
      throw failure(status);
    }),
  ];
  for (const answer of refused) {
    const { tablet, store, seen } = await setup(answer);
    await tablet.refresh();
    await tablet.save("a", reading());
    let late: (copy: unknown) => void = () => undefined;
    seen.copy = () => new Promise((resolve) => (late = resolve));
    const asked = tablet.refresh(true);
    await tick();
    await tablet.send(true);
    assert.equal(store.held.copy, null);
    assert.equal(tablet.copy(), null);
    // One that was on its way does not count any more.
    late(COPY);
    await asked;
    assert.equal(tablet.copy(), null);
    // Nobody can unlock it without the server any more.
    assert.ok(seen.stopped > 0);
  }
});

test("a tablet that a manager stopped sends and saves nothing more", async () => {
  const finish = {
    kind: "finish",
    session_id: "session-1",
    version: 2,
    request: { occurred_at: "2026-12-24T07:45:00Z", outcome: "completed" },
  } as EntryBody;
  const revoked = () => {
    throw Object.assign(failure(409), { detail: { code: "device_revoked" } });
  };
  for (const first of ["reading", "finish"]) {
    const { tablet, store, seen } = await setup(
      verdict("quarantined", "device_revoked"),
    );
    await tablet.refresh();
    if (first === "reading") await tablet.save("a", reading());
    await tablet.save("b", finish);
    const other = await setup(undefined, { store });
    // The end itself does not say which tablet sends it, so it asks before.
    seen.copy = revoked;
    await tablet.send(true);
    assert.deepEqual(seen.own, []);
    assert.deepEqual(tablet.view().waiting, []);
    assert.deepEqual(
      tablet.view().attention.map((one) => one.reason ?? one.status),
      first === "reading" ? ["device_revoked", "stopped"] : ["stopped"],
    );
    assert.match(
      outcome(tablet.view().attention.at(-1)!),
      /nobody here knows whether it arrived/,
    );
    assert.equal(tablet.view().stopped, true);
    assert.equal(await tablet.save("c", reading()), false);
    // Its author has seen it. Then it stands in the way of nothing.
    for (const { event_id } of tablet.view().attention)
      await tablet.dismiss(event_id);
    assert.equal(await other.tablet.save("c", reading()), false);
    const next = await setup(undefined, { store });
    assert.equal(next.tablet.view().stopped, true);
    assert.deepEqual(next.tablet.view().attention, []);
    assert.equal(await next.tablet.save("c", reading()), false);
  }
});

test("an end that was saved while something else was sent asks first, too", async () => {
  let answered: () => void = () => undefined;
  const { tablet, seen } = await setup(async (events) => {
    await new Promise<void>((resolve) => (answered = resolve));
    return verdict("accepted", null)(events);
  });
  await tablet.refresh();
  await tablet.save("a", reading());
  const sending = tablet.send(true);
  await tick();
  await tablet.save("b", {
    kind: "finish",
    session_id: "session-1",
    version: 2,
    request: { occurred_at: "2026-12-24T07:45:00Z", outcome: "completed" },
  } as EntryBody);
  seen.copy = () => {
    throw Object.assign(failure(409), { detail: { code: "device_revoked" } });
  };
  answered();
  await sending;
  assert.deepEqual(seen.own, []);
  assert.equal(tablet.view().stopped, true);
});

test("a stopped tablet shows no list, whatever cannot be written", async () => {
  for (const broken of ["stopped", "settle", "forget"] as const) {
    const { tablet, store, seen } = await setup();
    await tablet.refresh();
    await tablet.save("a", reading());
    const fail = async () => {
      throw new Error("QuotaExceededError");
    };
    if (broken === "forget") store.copies.forget = fail;
    else store.shelf[broken] = fail;
    seen.copy = () => {
      throw Object.assign(failure(409), { detail: { code: "device_revoked" } });
    };
    await tablet.refresh(true).catch(() => undefined);
    await tablet.load();
    assert.equal(tablet.copy(), null);
    assert.equal(tablet.view().stopped, true);
    if (broken === "stopped") continue;
    const next = await setup(undefined, { store });
    assert.equal(next.tablet.copy(), null);
  }
});

test("an entry that was stored counts as saved, whatever fails after that", async () => {
  const { tablet, store } = await setup();
  await tablet.refresh();
  const { rows, add } = store.shelf;
  store.shelf.add = async (row) => {
    await add(row);
    store.shelf.rows = async () => {
      throw new Error("UnknownError");
    };
  };
  assert.equal(await tablet.save("a", reading()), true);
  assert.equal(tablet.view().waiting.length, 1);
  Object.assign(store.shelf, { rows, add });
  assert.equal(await tablet.save("a", reading()), true);
  assert.equal(store.held.rows.length, 1);
});

test("a full storage does not bring back the list of a stopped tablet", async () => {
  const one = await setup();
  await one.tablet.refresh();
  const two = await setup(undefined, { store: one.store });
  let answer: (copy: unknown) => void = () => undefined;
  one.seen.copy = () => new Promise((resolve) => (answer = resolve));
  const asked = one.tablet.refresh(true);
  await tick();
  two.seen.copy = () => {
    throw failure(403);
  };
  const { keepFacts } = one.store.copies;
  one.store.copies.keepFacts = async () => {
    throw new Error("QuotaExceededError");
  };
  await two.tablet.refresh(true).catch(() => undefined);
  one.store.copies.keepFacts = keepFacts;
  answer(COPY);
  await asked;
  assert.equal(one.store.held.copy, null);
  assert.equal(one.tablet.copy(), null);
});

test("nothing is saved or ended while what was learned cannot be read", async () => {
  const { tablet, store } = await setup();
  await tablet.refresh();
  await tablet.reserveEnd("session-1", "2026-12-24T07:30:00Z", "end-1");
  const broken = { ...store.held.facts!, data: new ArrayBuffer(8) };
  store.held.facts = broken;
  await tablet.load();
  await tablet.refresh(true);
  await tablet.told([
    {
      session_id: "session-2",
      ended_at: null,
      started_at: "2026-12-24T07:00:00Z",
    },
  ]);
  assert.equal(store.held.facts, broken);
  assert.equal(tablet.copy(), null);
  assert.equal(tablet.view().unreadable, 1);
  assert.equal(tablet.endedHere("session-1"), true);
  const unread = { detail: { code: "store_unread", fields: ["serial"] } };
  const later = "2026-12-24T07:45:00Z";
  await assert.rejects(tablet.save("a", use()), unread);
  await assert.rejects(tablet.reserveEnd("session-2", later, "end-2"), unread);
  // The manager who removes it does not have to be somebody who scans.
  const manager = await setup(undefined, { store, scans: false });
  assert.equal(manager.tablet.view().unreadable, 1);
  await manager.tablet.forgetUnreadable();
  assert.equal(manager.tablet.view().unreadable, 0);
  await tablet.refresh(true);
  assert.equal(tablet.view().unreadable, 0);
  assert.equal(await tablet.save("a", use()), true);
});

test("a reading that had arrived counts, whatever is said about its copy", async () => {
  // The server compares them, and says so for the one that it has.
  const { tablet } = await setup((events) => ({
    results: events.map(({ sequence, event_id }) => ({
      sequence,
      event_id,
      status: event_id === "a" ? "accepted" : "quarantined",
      reason: event_id === "a" ? null : "device_revoked",
    })),
  }));
  await tablet.refresh();
  await tablet.save("a", reading());
  await tablet.save("b", reading());
  await tablet.send(true);
  const left = tablet.view().attention;
  assert.deepEqual(
    left.map((one) => one.event_id),
    ["b"],
  );
  assert.match(outcome(left[0]!), /this copy does not count.*Look on another/);
});

test("a start waits for a reading that another window is just saving", async () => {
  const one = await setup();
  const two = await setup(undefined, { store: one.store });
  const { device } = one.store.shelf;
  let slow = true;
  one.store.shelf.device = async () => {
    const found = await device();
    if (slow) {
      slow = false;
      await tick();
    }
    return found;
  };
  const saving = one.tablet.save("a", reading());
  await two.tablet.load();
  assert.equal(two.tablet.view().waiting.length, 1);
  await saving;
});

test("only the server says that it has this very reading", async () => {
  for (const [status, reason, left] of [
    ["conflict", "event_conflict", 1],
    ["quarantined", "command_conflict", 1],
    ["accepted", null, 0],
  ] as const) {
    const { tablet, known } = await setup(verdict(status, reason));
    // Something has this number there.
    known.add("a");
    await tablet.save("a", reading());
    await tablet.send(true);
    assert.equal(tablet.view().attention.length, left, String(reason));
    assert.equal(tablet.view().uncounted, left);
  }
});

test("a receipt alone never says that a use counted", async () => {
  const { tablet, known, seen } = await setup(
    verdict("quarantined", "command_conflict"),
  );
  // Something else has this number there.
  known.add("a");
  await tablet.save("a", use());
  await tablet.send(true);
  assert.equal(seen.sent.length, 1);
  assert.equal(tablet.view().attention[0]?.reason, "command_conflict");
});

test("a list on its way never brings back what a full tablet learned", async () => {
  const here = await setup();
  await here.tablet.refresh();
  const there = await setup(undefined, { store: here.store });
  let answer: (copy: unknown) => void = () => undefined;
  there.seen.copy = () => new Promise((resolve) => (answer = resolve));
  const asked = there.tablet.refresh(true);
  await tick();
  const { keepFacts } = here.store.copies;
  here.store.copies.keepFacts = async () => {
    throw new Error("QuotaExceededError");
  };
  await here.tablet.learn("SERIAL-9", null);
  // Now there is room again, and the answer from before comes.
  here.store.copies.keepFacts = keepFacts;
  answer(COPY);
  await asked;
  assert.equal(
    there.tablet.copy()?.serials.some((one) => one.serial === "SERIAL-9") ??
      false,
    false,
  );
});

test("a receipt for something else never ends a treatment", async () => {
  const { tablet, known, seen } = await setup();
  await tablet.refresh();
  known.add("b");
  await tablet.save("b", {
    kind: "finish",
    session_id: "session-1",
    version: 2,
    request: { occurred_at: "2026-12-24T07:45:00Z", outcome: "completed" },
  } as EntryBody);
  seen.refuse = Object.assign(failure(409), {
    detail: { code: "command_conflict" },
  });
  await tablet.send(true);
  assert.deepEqual(seen.own, ["b"]);
  assert.equal(tablet.view().attention[0]?.reason, "command_conflict");
});

test("only the same entry of the same person is saved already", async () => {
  const here = await setup();
  const conflict = { status: 409, message: "command_conflict" };
  assert.equal(await here.tablet.save("a", reading()), true);
  assert.equal(await here.tablet.save("a", reading()), true);
  const other = reading() as { request: { value: string } } & EntryBody;
  other.request = { ...other.request, value: "81" };
  await assert.rejects(here.tablet.save("a", other), conflict);
  const blair = await setup(undefined, { store: here.store, me: "blair" });
  await assert.rejects(blair.tablet.save("a", reading()), conflict);
  assert.equal(here.store.held.rows.length, 1);
});

test("a list that ends while a new one comes takes no correction with it", async () => {
  const here = await setup();
  await here.tablet.refresh();
  const there = await setup(undefined, { store: here.store });
  let answer: (copy: unknown) => void = () => undefined;
  there.seen.time = here.seen.time =
    Date.parse(COPY.taken_at) + 71.9 * 3_600_000;
  const fresh = {
    ...COPY,
    taken_at: new Date(there.seen.time).toISOString(),
  };
  there.seen.copy = () => new Promise((resolve) => (answer = resolve));
  const asked = there.tablet.refresh(true);
  await tick();
  await here.tablet.learn("SERIAL-9", null);
  there.seen.time = here.seen.time += 3_600_000;
  answer(fresh);
  await asked;
  const free = () =>
    there.tablet.copy()?.serials.some((one) => one.serial === "SERIAL-9");
  assert.notEqual(free(), true);
  // It asks again soon, and that answer began later.
  there.seen.copy = () => fresh;
  there.seen.time += 15_000;
  await there.tablet.refresh();
  assert.equal(free(), true);
});

test("an entry that was refused is not saved again by a repeat", async () => {
  const { tablet, seen } = await setup(verdict("quarantined", "no_cover"));
  await tablet.save("a", reading());
  await tablet.send(true);
  const refused = { status: 409, message: "entry_refused" };
  await assert.rejects(tablet.save("a", reading()), refused);
  assert.equal(seen.sent.length, 1);
});

test("a repeat asks the store whether another window knows more", async () => {
  const one = await setup();
  await one.tablet.save("a", reading());
  const two = await setup(verdict("quarantined", "no_cover"), {
    store: one.store,
  });
  await two.tablet.send(true);
  // This window has not heard of it yet.
  assert.equal(one.tablet.view().waiting.length, 1);
  const refused = { status: 409, message: "entry_refused" };
  await assert.rejects(one.tablet.save("a", reading()), refused);
  // And one that only the other window has is not saved twice.
  await two.tablet.save("b", reading());
  assert.equal(await one.tablet.save("b", reading()), true);
  assert.equal(one.store.held.rows.length, 2);
});

test("a reading that was settled while it waited its turn is not saved", async () => {
  const { tablet, store } = await setup();
  const save = (still: boolean) =>
    tablet.save("a", reading(), undefined, undefined, () => still);
  await assert.rejects(save(false), { message: "settled_meanwhile" });
  assert.equal(store.held.rows.length, 0);
  assert.equal(await save(true), true);
  assert.equal(store.held.rows.length, 1);
});
