import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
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
const { mountStrip } = await import("./strip.ts");
const {
  savedHere,
  sendOrSave,
  readOrCopy,
  sendReadingsFirst,
  tabletChanged,
  useTablet,
  watchTablet,
} = await import("./offline.ts");

const START = Date.parse("2026-12-24T08:00:00Z");
const reading = (value = "0.05"): EntryBody => ({
  kind: "reading",
  request: {
    meter_id: "meter-1",
    value,
    unit: "ppm",
    captured_at: "2026-12-24T08:00:00Z",
  },
});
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
    full: false,
  };
  const shelf: Shelf = {
    device: async () => held.device,
    begin: async (first) => (held.device ??= first),
    enrolled: async () => {
      held.device = { ...held.device!, enrolled: true };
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
    copy: async () => held.copy,
    keepCopy: async (copy) => {
      held.copy = copy;
    },
    close: () => undefined,
  };
  return { held, shelf };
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
  options: { me?: string; store?: ReturnType<typeof memory> } = {},
) {
  const store = options.store ?? memory();
  const seen = {
    sent: [] as Sent[],
    enrolled: [] as string[],
    time: START,
    copies: 0,
    copy: (): unknown => COPY,
  };
  const known = new Set<string>();
  let ids = 0;
  const tablet = createTablet({
    shelf: store.shelf,
    me: options.me ?? "avery",
    changed: () => undefined,
    now: () => seen.time,
    createId: () => `id-${++ids}`,
    alone: (_name, work) => work(),
    server: {
      sync: async (_device, events) => {
        seen.sent.push(events);
        return (await answer(events)) as never;
      },
      known: async (key) => known.has(key),
      copy: async () => {
        seen.copies++;
        return seen.copy() as never;
      },
      enrol: async (device) => {
        seen.enrolled.push(`${device.device_id}/${device.enrol_key}`);
      },
    },
  });
  if (!store.held.device) await tablet.setUp();
  await tablet.load();
  return { tablet, store, seen, known };
}
const verdict = (status: string, reason: string | null) => (events: Sent) => ({
  results: events.map(({ sequence, event_id }) => ({
    sequence,
    event_id,
    status,
    reason,
  })),
});

test("an entry is encrypted, survives a restart and is sent once", async () => {
  const { tablet, store, seen } = await setup();
  assert.equal(await tablet.save("a", use()), true);
  const raw = new TextDecoder().decode(store.held.rows[0]!.data);
  for (const secret of ["SERIAL-9", "avery", "session-1"])
    assert.ok(!raw.includes(secret));
  assert.equal(store.held.device!.key.extractable, false);
  assert.equal(tablet.waitsFor("session-1"), true);

  const later = await setup(undefined, { store });
  assert.equal(later.tablet.view().waiting.length, 1);
  await later.tablet.send(true);
  await later.tablet.send(true);
  assert.deepEqual(later.seen.sent, [
    [{ sequence: 1, event_id: "a", recorded_by: "avery", body: use() }],
  ]);
  assert.equal(store.held.rows.length, 0);
  assert.equal(seen.sent.length, 0);
});

test("the same request is saved once, and numbers are never used again", async () => {
  const { tablet, store, seen } = await setup();
  await tablet.save("a", reading());
  await tablet.save("a", reading());
  assert.equal(store.held.rows.length, 1);
  await tablet.send(true);
  await tablet.save("b", reading());
  await tablet.send(true);
  assert.deepEqual(
    seen.sent.map((events) => events.map((event) => event.sequence)),
    [[1], [2]],
  );
});

test("a tablet that nobody set up says that it saved nothing", async () => {
  const { shelf, held } = memory();
  const tablet = createTablet({
    shelf,
    me: "avery",
    changed: () => undefined,
    alone: (_name, work) => work(),
    server: {} as Server,
  });
  await tablet.load();
  assert.equal(await tablet.save("a", reading()), false);
  assert.equal(held.rows.length, 0);
  assert.equal(tablet.view().enrolled, null);
});

test("a lost answer to the set-up repeats the identical request", async () => {
  const store = memory();
  const asked: string[] = [];
  const tablet = createTablet({
    shelf: store.shelf,
    me: "avery",
    changed: () => undefined,
    alone: (_name, work) => work(),
    server: {
      enrol: async (device: Device) => {
        asked.push(
          [device.device_id, device.enrol_key, device.enrol_at].join(),
        );
        if (asked.length === 1) throw new TypeError("network");
      },
    } as unknown as Server,
  });
  await assert.rejects(tablet.setUp());
  assert.equal(await tablet.save("a", reading()), false);
  await tablet.setUp();
  assert.equal(asked.length, 2);
  assert.equal(asked[0], asked[1]);
  assert.equal(tablet.view().enrolled, true);
});

test("another person sees only a count, and sends nothing of it", async () => {
  const first = await setup();
  await first.tablet.save("a", reading());
  await first.tablet.save("b", use());
  const { tablet, seen, store } = await setup(undefined, {
    store: first.store,
    me: "blair",
  });
  await tablet.send(true);
  assert.equal(seen.sent.length, 0);
  const view = tablet.view();
  assert.deepEqual(
    [view.waiting.length, view.attention.length, view.others],
    [0, 0, 2],
  );
  assert.equal(view.otherReadings, 1);
  // The session is still marked, so nobody enters this use twice.
  assert.equal(tablet.waitsFor("session-1"), true);
  await tablet.dismiss("a");
  assert.equal(store.held.rows.length, 2);
});

for (const [status, reason] of [
  ["contested", "serial_in_use"],
  ["quarantined", "no_cover"],
  ["conflict", "sequence_conflict"],
] as const)
  test(`${status} stays until its author has dealt with it`, async () => {
    const { tablet, store, seen } = await setup(verdict(status, reason));
    await tablet.save("a", use());
    await tablet.dismiss("a");
    assert.equal(store.held.rows.length, 1);
    assert.equal(tablet.waitsFor("session-1"), true);
    await tablet.send(true);
    assert.equal(tablet.waitsFor("session-1"), false);
    await tablet.refresh();
    assert.equal(tablet.copy()!.serials[0]!.in_use, false);
    await tablet.send(true);
    assert.equal(seen.sent.length, 1);
    assert.deepEqual(
      tablet.view().attention.map((entry) => [entry.status, entry.reason]),
      [[status, reason]],
    );
    await tablet.dismiss("a");
    assert.equal(store.held.rows.length, 0);
  });

test("retry is no answer, so the entry waits and is sent again later", async () => {
  const { tablet, seen } = await setup(verdict("retry", "other_person"));
  await tablet.save("a", reading());
  await tablet.send(true);
  assert.equal(tablet.view().waiting.length, 1);
  await tablet.send();
  assert.equal(seen.sent.length, 1);
  seen.time += 10_000;
  await tablet.send();
  assert.equal(seen.sent.length, 2);
});

test("without an answer it waits longer each time, up to five minutes", async () => {
  const { tablet, seen } = await setup(() => {
    throw new TypeError("network");
  });
  await tablet.save("a", reading());
  await tablet.send(true);
  assert.equal(tablet.view().reached, false);
  const waits: number[] = [];
  for (let n = 0; n < 7; n++) {
    const before = seen.time;
    const count = seen.sent.length;
    while (seen.sent.length === count) {
      seen.time += 5_000;
      await tablet.send();
    }
    waits.push((seen.time - before) / 1000);
  }
  assert.deepEqual(waits, [20, 40, 80, 160, 300, 300, 300]);
  assert.equal(tablet.view().waiting.length, 1);
});

test("a server that refuses the tablet loses nothing", async () => {
  const { tablet, store } = await setup(() => {
    throw failure(404);
  });
  await tablet.save("a", reading());
  await tablet.send(true);
  assert.equal(tablet.view().refused, "404");
  assert.equal(store.held.rows.length, 1);
});

test("one unreadable entry does not hold back the others", async () => {
  const { tablet, seen } = await setup((events) => {
    if (events.some((event) => event.event_id === "b")) throw failure(422);
    return verdict("accepted", null)(events);
  });
  for (const key of ["a", "b", "c"]) await tablet.save(key, reading());
  await tablet.send(true);
  assert.equal(seen.sent.length, 4);
  assert.deepEqual(
    tablet.view().attention.map((entry) => [entry.event_id, entry.status]),
    [["b", "rejected"]],
  );
  assert.equal(tablet.view().waiting.length, 0);
});

test("more than one request is needed for more than fifty", async () => {
  const { tablet, seen } = await setup();
  for (let n = 0; n < 51; n++) await tablet.save(`k${n}`, reading());
  await tablet.send(true);
  assert.deepEqual(
    seen.sent.map((events) => events.length),
    [50, 1],
  );
});

test("a use that arrived the first time is not sent again", async () => {
  const { tablet, known, seen, store } = await setup();
  await tablet.save("a", use());
  known.add("a");
  await tablet.send(true);
  assert.equal(seen.sent.length, 0);
  assert.equal(store.held.rows.length, 0);
});

test("a use that arrives while it is sent again is no conflict", async () => {
  const found = await setup((events) => {
    found.known.add("a");
    return verdict("quarantined", "command_conflict")(events);
  });
  await found.tablet.save("a", use());
  await found.tablet.send(true);
  assert.equal(found.store.held.rows.length, 0);
});

test("an entry that cannot be opened is counted, not hidden", async () => {
  const { tablet, store } = await setup();
  await tablet.save("a", reading());
  await tablet.save("b", reading());
  // Content that belongs to another entry does not open.
  store.held.rows[1]!.data = store.held.rows[0]!.data;
  store.held.rows[1]!.iv = store.held.rows[0]!.iv;
  await tablet.load();
  assert.equal(tablet.view().unreadable, 1);
  assert.equal(tablet.view().waiting.length, 1);
});

test("only a missing answer is saved here", async () => {
  const { tablet, store } = await setup();
  useTablet(tablet);
  const never = new AbortController().signal;
  const go = (error: unknown) =>
    sendOrSave("k", reading(), () => Promise.reject(error), never);
  for (const status of [403, 404, 409, 422])
    await assert.rejects(go(failure(status)));
  assert.equal(store.held.rows.length, 0);
  assert.deepEqual(await go(new TypeError("network")), { saved_here: true });
  assert.deepEqual(await go(failure(503)), { saved_here: true });
  assert.deepEqual(await go(failure(401)), { saved_here: true });
  assert.equal(store.held.rows.length, 1);
  const answer = { receipt: 1 };
  assert.equal(
    await sendOrSave("n", reading(), async () => answer, never),
    answer,
  );
  assert.ok(!savedHere(answer));
  useTablet(undefined);
  await assert.rejects(go(new TypeError("network")));
});

test("a request that hangs is saved, and full storage is never called saved", async () => {
  const { tablet, store } = await setup();
  useTablet(tablet);
  const hang = (signal: AbortSignal) =>
    new Promise<object>((_resolve, reject) =>
      signal.addEventListener("abort", () => reject(signal.reason)),
    );
  const never = new AbortController().signal;
  // Node may end while only this timer is left.
  const alive = setTimeout(() => undefined, 5_000);
  assert.deepEqual(await sendOrSave("a", reading(), hang, never, 10), {
    saved_here: true,
  });
  store.held.full = true;
  await assert.rejects(sendOrSave("b", reading(), hang, never, 10));
  clearTimeout(alive);
  assert.equal(store.held.rows.length, 1);
  useTablet(undefined);
});

test("a start waits for the readings of this tablet", async () => {
  let up = false;
  const { tablet, seen } = await setup((events) => {
    if (!up) throw new TypeError("network");
    return verdict("accepted", null)(events);
  });
  useTablet(tablet);
  await sendReadingsFirst();
  await tablet.save("u", use());
  await sendReadingsFirst();
  assert.equal(seen.sent.length, 0);
  await tablet.save("a", reading());
  await assert.rejects(sendReadingsFirst(), (error: unknown) => {
    const { detail } = error as { detail: { code: string } };
    return detail.code === "readings_unsent";
  });
  up = true;
  await sendReadingsFirst();
  assert.equal(tablet.view().waiting.length, 0);
  useTablet(undefined);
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
const entry = (status: string | null, reason: string | null = null) => ({
  event_id: "e",
  recorded_by: "avery",
  saved_at: "",
  body: use(),
  status,
  reason,
});

test("the strip offers the set-up only to somebody who may do it", async () => {
  const nurse = shown({ enrolled: null });
  assert.ok(nurse.at('[data-tablet="absent"]'));
  assert.equal(nurse.at('[data-set-up="true"]'), null);
  const manager = shown({ enrolled: false }, true);
  (manager.at('[data-set-up="true"]') as FakeElement).click();
  await settle();
  assert.deepEqual(manager.calls, ["setUp/"]);
});

test("the strip says what only this tablet knows", () => {
  const page = shown({
    waiting: [entry(null)],
    reached: false,
    others: 2,
    otherReadings: 1,
    unreadable: 1,
    refused: "404",
  });
  for (const words of [
    "1 saved on this tablet only",
    "No connection",
    "SERIAL-9",
    "2 from other people wait",
    "read the meters again",
    "cannot be read",
    "(404)",
  ])
    assert.ok(page.text().includes(words), words);
  (page.at('[data-send-now="true"]') as FakeElement).click();
  assert.deepEqual(page.calls, ["send/true"]);
  assert.ok(shown({}).at('[data-tablet="ready"]'));
});

test("each outcome is explained, and its author closes it", () => {
  for (const [status, reason, words] of [
    ["contested", "serial_in_use", "a review is open"],
    ["quarantined", "clock_ahead", "the clock of this tablet was ahead"],
    ["quarantined", "wrong_state", "it was refused (wrong state)"],
    ["conflict", "sequence_conflict", "enter it again"],
    ["rejected", "", "enter it again"],
  ] as const) {
    const page = shown({ attention: [entry(status, reason)] });
    assert.ok(page.text().includes(words), words);
    (page.at('[data-dismiss="e"]') as FakeElement).click();
    assert.deepEqual(page.calls, ["dismiss/e"]);
  }
});

test("whoever watches the tablet hears of changes until it stops", () => {
  let heard = 0;
  const stop = watchTablet(() => heard++);
  tabletChanged();
  stop();
  tabletChanged();
  assert.equal(heard, 1);
});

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
  seen.time += 12 * 3_600_000;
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
