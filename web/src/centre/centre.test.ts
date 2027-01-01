import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { CentreOperations, LoopView, ShiftReadiness } from "./types.ts";

const { mountCentre } = await import("./centre.ts");
const { plain, toCode } = await import("../shell/words.ts");

const START = Date.parse("2026-12-01T08:00:00Z");
const DUE = "2026-12-01T18:00";

function loop(changes: Partial<LoopView> = {}): LoopView {
  return {
    loop_id: "loop-1",
    loop_version: 3,
    readiness: "released",
    policy_revision: 1,
    checked_at: "2026-12-01T08:00:00Z",
    holds: [],
    checks: [],
    ...changes,
  };
}
const HELD = loop({
  readiness: "held",
  holds: [
    { hold_id: "h", policy_version: "1", opened_at: "2026-12-01T07:00:00Z" },
  ],
});

function shift(changes: Partial<ShiftReadiness> = {}): ShiftReadiness {
  const ready = { status: "ready", need: 1, have: 1, short: 0 } as const;
  return {
    service_date: "2026-12-01",
    shift_code: "AM",
    as_of: "2026-12-01T08:00:00Z",
    revision: 2,
    recipe_id: null,
    bookings: 1,
    stations: ready,
    kits: ready,
    staff: { status: "unknown", need: null, have: null, short: 0 },
    loops: [],
    missing_readings: [],
    gaps: ["staff_unknown", "kits_short"],
    tasks: [],
    ...changes,
  };
}

type Changes = Partial<Record<keyof CentreOperations, unknown>>;
const STATION = {
  station_id: "station-1",
  loop_id: "loop-1",
  loop_version: 3,
  readiness: "released",
  out_of_service: false,
};

function setup(changes: Changes = {}, denied: string[] = []) {
  let keys = 0;
  let time = START;
  const timers: { every: number; action: () => void }[] = [];
  const operations = {
    can: (action: string) => !denied.includes(action),
    me: "person-me",
    initialServiceDate: "2026-12-01",
    createIdempotencyKey: () => `key-${++keys}`,
    now: () => time,
    every: (every: number, action: () => void) => {
      const timer = { every, action };
      timers.push(timer);
      return () => timers.splice(timers.indexOf(timer), 1);
    },
    readStations: async () => ({
      stations: [STATION],
    }),
    readLoop: async () => loop(),
    readOutages: async () => ({ faults: [] }),
    readKits: async () => ({ kits: [] }),
    readShift: async () => shift(),
    recordReading: async () => ({ review: null, held: false }),
    openOutage: async () => ({}),
    returnAsset: async () => ({}),
    recordShiftCheck: async () => ({ shift: shift() }),
    closeHandoverTask: async () => ({}),
    releaseLoop: async () => ({}),
    confirm: async () => "proof-1",
    ...changes,
  } as unknown as CentreOperations;
  const { root, page } = createPage();
  const dispose = mountCentre(root, operations);
  const at = (name: string, value?: string): FakeElement | null =>
    page.querySelector(
      value === undefined ? `[data-${name}]` : `[data-${name}="${value}"]`,
    );
  const click = async (name: string, value?: string) => {
    const node = at(name, value);
    assert.ok(node, `${name} ${value ?? ""}`);
    node.click();
    await settle();
  };
  const type = (name: string, value: string) => {
    const node = at(`field-${name}`);
    assert.ok(node, name);
    node.value = value;
    node.dispatchEvent({ type: "input" });
    node.dispatchEvent({ type: "change" });
  };
  const pass = async (seconds: number, every = 10_000) => {
    time += seconds * 1000;
    for (const timer of [...timers]) if (timer.every === every) timer.action();
    await settle();
  };
  return { page, at, click, type, pass, dispose, timers };
}

function later<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((yes, no) => ((resolve = yes), (reject = no)));
  return { promise, resolve, reject };
}

test("nothing can start before the first answer", async () => {
  const first = later<LoopView>();
  const { page, at } = setup({ readLoop: () => first.promise });
  await settle();
  assert.equal(at("start", "allowed"), null);
  assert.match(page.textContent, /Looking at the centre/);
  first.resolve(loop());
  await settle();
  assert.ok(at("start", "allowed"));
});

test("a hold shows itself and blocks its stations", async () => {
  let now = loop();
  const { page, at, pass } = setup({ readLoop: async () => now });
  await settle();
  assert.equal(at("hold"), null);
  now = HELD;
  await pass(10);
  assert.ok(at("hold", "loop-1"));
  assert.equal(at("hold")!.getAttribute("role"), "alert");
  assert.ok(at("start", "blocked"));
  assert.equal(at("start", "allowed"), null);
  assert.match(page.textContent, /Running sessions can be ended/);
});

test("a hold that is open blocks even while the state still says released", async () => {
  const { at } = setup({
    readLoop: async () => loop({ holds: HELD.holds }),
  });
  await settle();
  assert.ok(at("hold", "loop-1"));
  assert.equal(at("start", "allowed"), null);
});

test("an ended release and a broken station block as well", async () => {
  const released = { readiness: "released" };
  for (const [station, state] of [
    [{ readiness: "stale" }, "released"],
    [{ readiness: "unknown" }, "released"],
    [{ ...released, out_of_service: true }, "released"],
    [released, "stale"],
    [released, "unknown"],
  ] as const) {
    const { at } = setup({
      readStations: async () => ({
        stations: [
          {
            station_id: "station-1",
            loop_id: "loop-1",
            loop_version: 3,
            ...station,
          },
        ],
      }),
      readLoop: async () => loop({ readiness: state }),
    });
    await settle();
    assert.ok(at("start", "blocked"), JSON.stringify([station, state]));
    assert.equal(at("start", "allowed"), null);
  }
});

test("without a connection nothing is known until it is back", async () => {
  let online = true;
  const { at, pass } = setup({
    readLoop: async () => {
      if (!online) throw new Error("offline");
      return loop();
    },
  });
  await settle();
  assert.ok(at("start", "allowed"));
  online = false;
  await pass(10);
  assert.ok(at("centre-unknown"));
  assert.ok(at("start", "blocked"));
  assert.ok(at("loop", "loop-1/unknown"));
  online = true;
  await pass(10);
  assert.equal(at("centre-unknown"), null);
  assert.ok(at("start", "allowed"));
});

test("an answer that never comes makes the last one too old", async () => {
  let hang = false;
  const { at, pass } = setup({
    readLoop: () => (hang ? new Promise(() => {}) : Promise.resolve(loop())),
  });
  await settle();
  hang = true;
  await pass(30, 1000);
  assert.ok(at("start", "allowed"));
  await pass(1, 1000);
  assert.ok(at("start", "blocked"));
  assert.ok(at("centre-unknown"));
});

test("a slow answer counts from its question and never replaces a later one", async () => {
  const slow = later<LoopView>();
  let calls = 0;
  const { at, pass } = setup({
    readLoop: () => {
      calls += 1;
      if (calls === 1) return slow.promise;
      return Promise.resolve(HELD);
    },
  });
  await settle();
  await pass(10);
  assert.ok(at("hold", "loop-1"));
  slow.resolve(loop());
  await settle();
  assert.ok(at("hold", "loop-1"));

  const late = later<LoopView>();
  const other = setup({ readLoop: () => late.promise });
  await other.pass(31, 1000);
  late.resolve(loop());
  await settle();
  assert.ok(other.at("start", "blocked"));
});

test("a reading is saved only when the server says so", async () => {
  const answer = later<{ review: null; held: boolean }>();
  const { at, click, type, pass } = setup({
    recordReading: () => answer.promise,
  });
  await settle();
  type("meter", "11111111-1111-4111-8111-111111111111");
  type("value", "0.4");
  type("unit", "mg/L");
  await click("save-reading");
  assert.ok(at("sending", "reading"));
  assert.equal(at("saved"), null);
  assert.equal(at("save-reading")!.disabled, true);
  await pass(10);
  assert.equal(at("saved"), null);
  answer.resolve({ review: null, held: true });
  await settle();
  assert.match(at("saved", "reading")!.textContent, /put the loop on hold/);
  assert.equal(at("field-value")!.value, "");
});

test("a lost answer repeats the same reading with its first time", async () => {
  const tries: unknown[] = [];
  const { at, click, type, pass } = setup({
    recordReading: async (input: unknown) => {
      tries.push(input);
      if (tries.length === 1) throw new Error("lost");
      if (tries.length === 2) throw { status: 503, detail: null };
      return { review: "wrong_unit", held: false };
    },
  });
  await settle();
  type("meter", "11111111-1111-4111-8111-111111111111");
  type("value", "0.4");
  type("unit", "ppm");
  await click("save-reading");
  assert.ok(at("unanswered", "reading"));
  assert.equal(at("save-reading")!.disabled, true);
  await pass(60);
  await click("retry", "reading");
  assert.ok(at("unanswered", "reading"));
  await click("retry", "reading");
  assert.equal(tries.length, 3);
  assert.deepEqual(tries[1], tries[0]);
  assert.deepEqual(tries[2], tries[0]);
  assert.match(at("saved", "reading")!.textContent, /cannot be used/);
});

test("a refused reading can be corrected and is a new request", async () => {
  const keys: string[] = [];
  const { at, click, type } = setup({
    recordReading: async ({ key }: { key: string }) => {
      keys.push(key);
      if (keys.length === 1)
        throw { status: 404, detail: { code: "unknown_meter" } };
      return { review: null, held: false };
    },
  });
  await settle();
  await click("save-reading");
  assert.match(at("refused", "reading")!.textContent, /Enter the meter/);
  assert.equal(keys.length, 0);
  type("meter", "11111111-1111-4111-8111-111111111111");
  type("value", "0.4");
  type("unit", "mg/L");
  await click("save-reading");
  assert.match(at("refused", "reading")!.textContent, /No meter/);
  assert.equal(at("field-value")!.value, "0.4");
  type("meter", "22222222-2222-4222-8222-222222222222");
  // The value was entered for the other meter.
  assert.equal(at("field-value")!.value, "");
  type("value", "0.4");
  await click("save-reading");
  assert.ok(at("saved", "reading"));
  assert.deepEqual(keys, ["key-1", "key-2"]);
});

test("looking again keeps what is typed and where the keyboard is", async () => {
  const { at, type, pass } = setup();
  await settle();
  type("meter", "11111111-1111-4111-8111-111111111111");
  const field = at("field-meter")!;
  field.focus();
  await pass(10);
  assert.equal(at("field-meter"), field);
  assert.equal(field.ownerDocument.activeElement, field);
  assert.equal(field.value, "11111111-1111-4111-8111-111111111111");
});

test("a gap without an owner stops the handover", async () => {
  const saved: { body: Record<string, unknown> }[] = [];
  const { at, click, type } = setup({
    recordShiftCheck: async (input: { body: Record<string, unknown> }) => {
      saved.push(input);
      return { shift: shift() };
    },
  });
  await settle();
  assert.ok(at("gap", "staff_unknown/unowned"));
  assert.ok(at("gap", "kits_short/unowned"));
  // Enough staff closes that gap. The kits are still short.
  type("present", "3");
  type("needed", "3");
  await settle();
  assert.equal(at("gap", "staff_unknown/unowned"), null);
  await click("save-shift");
  assert.match(at("refused", "shift")!.textContent, /needs an owner/);
  assert.equal(saved.length, 0);
  await click("owner-me", "kits_short");
  type("due-kits_short", DUE);
  await click("save-shift");
  assert.ok(at("saved", "shift"));
  assert.deepEqual(saved[0]!.body, {
    checked_at: "2026-12-01T08:00:00.000Z",
    previous_revision: 2,
    recipe_id: null,
    staff: { present: 3, needed: 3 },
    tasks: [
      {
        kind: "gap",
        reason: "kits_short",
        owner_id: "person-me",
        due_at: new Date(DUE).toISOString(),
      },
    ],
  });
});

test("too few staff is a gap of its own", async () => {
  const { at, type } = setup();
  await settle();
  type("present", "1");
  type("needed", "3");
  await settle();
  assert.ok(at("gap", "staff_short/unowned"));
  assert.equal(at("gap", "staff_unknown/unowned"), null);
});

test("an owned gap needs no second owner, and a late one says so", async () => {
  const { page, at } = setup({
    readShift: async () =>
      shift({
        gaps: ["staff_unknown", "kits_short"],
        tasks: [
          {
            task_id: "t",
            kind: "gap",
            reason: "kits_short",
            subject_ref: null,
            owner_id: "somebody",
            due_at: "2026-12-01T07:00:00Z",
            opened_at: "2026-12-01T06:00:00Z",
          },
        ],
      }),
  });
  await settle();
  assert.ok(at("gap", "kits_short/owned"));
  assert.equal(at("field-owner-kits_short"), null);
  assert.match(page.textContent, /Owner somebody, due .*\(overdue\)/);
  assert.equal(at("close-task"), null);
});

test("nobody hands over from a page that is out of date", async () => {
  let online = true;
  let saved = 0;
  const { at, click, type, pass } = setup({
    readShift: async () => {
      if (!online) throw new Error("offline");
      return shift({ gaps: [] });
    },
    recordShiftCheck: async () => (saved += 1),
  });
  await settle();
  type("present", "2");
  type("needed", "2");
  online = false;
  await pass(10);
  await click("save-shift");
  assert.match(at("refused", "shift")!.textContent, /out of date/);
  assert.equal(saved, 0);
});

test("only the care team closes a clinical task", async () => {
  const task = (kind: "action" | "clinical") => ({
    task_id: kind,
    kind,
    reason: "call_family",
    subject_ref: null,
    owner_id: "somebody",
    due_at: "2026-12-02T07:00:00Z",
    opened_at: "2026-12-01T06:00:00Z",
  });
  const closed: { task_id: string; body: { outcome: string } }[] = [];
  const changes = {
    readShift: async () =>
      shift({ gaps: [], tasks: [task("action"), task("clinical")] }),
    closeHandoverTask: async (input: (typeof closed)[number]) =>
      closed.push(input),
  };
  const manager = setup(changes, ["handover.close_clinical"]);
  await settle();
  assert.ok(manager.at("close-task", "action"));
  assert.equal(manager.at("close-task", "clinical"), null);
  const nurse = setup(changes);
  await settle();
  await nurse.click("close-task", "clinical");
  assert.equal(closed.length, 0);
  nurse.type("outcome-clinical", "Family was called");
  await nurse.click("close-task", "clinical");
  assert.equal(closed[0]!.task_id, "clinical");
  assert.equal(closed[0]!.body.outcome, "family_was_called");
});

test("a broken asset has an owner, a due time and a way back", async () => {
  const opened: { asset_id: string; body: Record<string, unknown> }[] = [];
  const returned: { fault_id: string }[] = [];
  const { page, at, click, type } = setup({
    readOutages: async () => ({
      faults: [
        {
          fault_id: "fault-1",
          asset_id: "pump",
          station_id: "station-1",
          reason: "pump_leaks",
          owner_id: "somebody",
          due_at: "2026-12-01T07:00:00Z",
          opened_at: "2026-12-01T06:00:00Z",
        },
      ],
    }),
    openOutage: async (input: (typeof opened)[number]) => opened.push(input),
    returnAsset: async (input: { fault_id: string }) => returned.push(input),
  });
  await settle();
  assert.match(page.textContent, /Pump leaks.*\(overdue\)/);
  type("asset", "chair");
  type("reason", "Arm is broken!");
  await click("save-fault");
  assert.ok(at("refused", "faults"));
  assert.equal(opened.length, 0);
  type("due-fault", DUE);
  await click("owner-me", "fault");
  await click("save-fault");
  assert.equal(opened.pop()!.body.station_id, null);
  assert.match(at("saved", "faults")!.textContent, /stopped no station/);
  type("asset", "chair");
  type("reason", "Arm is broken!");
  type("station", "station-1");
  type("due-fault", DUE);
  await click("owner-me", "fault");
  await click("save-fault");
  assert.equal(opened[0]!.asset_id, "chair");
  assert.deepEqual(opened[0]!.body, {
    observed_at: "2026-12-01T08:00:00.000Z",
    station_id: "station-1",
    reason: "arm_is_broken",
    owner_id: "person-me",
    due_at: new Date(DUE).toISOString(),
  });
  await click("return", "fault-1");
  assert.equal(returned[0]!.fault_id, "fault-1");
});

test("each part appears only with its right", async () => {
  const { at } = setup({}, [
    "reading.record",
    "fault.open",
    "fault.return",
    "handover.record",
    "handover.close",
  ]);
  await settle();
  for (const name of ["save-reading", "save-fault", "save-shift", "return"])
    assert.equal(at(name), null, name);
  assert.ok(at("start", "allowed"));
  const outside = setup({}, ["station.read", "loop.read", "fault.read"]);
  await settle();
  assert.equal(outside.at("start"), null);
  assert.ok(outside.at("save-shift"));
});

test("an old, missing or unusable reading says so", async () => {
  const check = {
    unit: "mg/L",
    maximum: "0.1",
    max_age_minutes: 60,
    reading_id: "r",
    value: "0.05",
    reading_unit: "mg/L",
    review: null,
  };
  const { at } = setup({
    readLoop: async () =>
      loop({
        checks: [
          { ...check, kind: "good", captured_at: "2026-12-01T07:30:00Z" },
          { ...check, kind: "aged", captured_at: "2026-12-01T06:30:00Z" },
          {
            ...check,
            kind: "wrong",
            captured_at: "2026-12-01T07:30:00Z",
            review: "wrong_unit",
          },
          { ...check, kind: "none", value: null, captured_at: null },
        ],
      }),
  });
  await settle();
  for (const state of ["good/read", "aged/old", "wrong/review", "none/missing"])
    assert.ok(at("check", state), state);
});

test("another shift never shows the numbers of the last one", async () => {
  const next = later<ShiftReadiness>();
  const { at, type } = setup({
    readShift: ({ shift_code }: { shift_code: string }) =>
      shift_code === "AM" ? Promise.resolve(shift()) : next.promise,
  });
  await settle();
  assert.ok(at("save-shift"));
  type("shift", "PM");
  await settle();
  assert.equal(at("save-shift"), null);
  assert.equal(at("resource"), null);
  next.resolve(shift({ gaps: [] }));
  await settle();
  assert.ok(at("save-shift"));
});

test("a number loses only the zeros that say nothing", () => {
  assert.deepEqual(["60.000000", "0.050000", "100", "0"].map(plain), [
    "60",
    "0.05",
    "100",
    "0",
  ]);
});

test("a closed view stops looking and ignores late answers", async () => {
  const answer = later<LoopView>();
  const { page, dispose, timers } = setup({ readLoop: () => answer.promise });
  await settle();
  dispose();
  answer.resolve(loop());
  await settle();
  assert.equal(page.textContent, "");
  assert.equal(timers.length, 0);
});

test("a reason becomes a code that the server accepts", () => {
  assert.equal(toCode("  Pump leaks! "), "pump_leaks");
  assert.equal(toCode("2nd pump"), "nr_2nd_pump");
  assert.equal(toCode("???"), "");
});

const CHECKED = {
  kind: "tds",
  unit: "ppm",
  maximum: "50.000000",
  max_age_minutes: 30,
  reading_id: "reading-1",
  value: "12.000000",
  reading_unit: "ppm",
  captured_at: new Date(START).toISOString(),
  review: null,
};
const RUNNING = [
  {
    session_id: "session-1",
    station_id: "station-1",
    source_booking_id: "B-1",
    patient_ref: "PAT-7",
  },
];

test("a hold names the patients who are running on its loop", async () => {
  const on = (running: unknown) =>
    setup({
      readLoop: async () => loop({ ...HELD, running } as Partial<LoopView>),
    });
  const busy = on(RUNNING);
  await settle();
  assert.ok(busy.at("on-loop", "B-1"));
  assert.match(busy.page.textContent, /patient PAT-7.*station station-1/);
  const empty = on([]);
  await settle();
  assert.match(empty.page.textContent, /Nobody is running on this loop/);
  // Unknown is never shown as nobody.
  const hidden = on(null);
  await settle();
  assert.doesNotMatch(hidden.page.textContent, /running on this loop/);
});

test("a check that is not in order names the patients too", async () => {
  const { at, page } = setup({
    readLoop: async () =>
      loop({
        readiness: "stale",
        running: RUNNING,
        checks: [{ ...CHECKED, maximum: "5.000000" }],
      }),
  });
  await settle();
  assert.ok(at("on-loop", "B-1"));
  assert.ok(at("check", "tds/over"));
  assert.match(page.textContent, /Above the limit/);
  assert.ok(at("start", "blocked"));
});

test("a reading that waits on this tablet blocks its starts", async () => {
  let waits = true;
  let looks = 0;
  let slow: (value: unknown) => void = () => {};
  const { at, pass, page } = setup({
    readingsWait: () => waits,
    readStations: () =>
      ++looks === 1
        ? Promise.resolve({ stations: [STATION] })
        : new Promise((resolve) => (slow = resolve)),
  });
  await settle();
  assert.equal(at("start", "allowed"), null);
  assert.match(page.textContent, /may wait on this tablet/);
  // It arrived, and may have put the water on hold since the last look.
  waits = false;
  const before = looks;
  await pass(1, 1000);
  assert.equal(looks, before + 1);
  assert.equal(at("start", "allowed"), null);
  slow({ stations: [STATION] });
  await settle();
  assert.ok(at("start", "allowed"));
});

test("a release sends the readings that were on the screen, with a proof", async () => {
  const sent: unknown[] = [];
  const asked: string[] = [];
  const { at, click, page } = setup({
    readLoop: async () =>
      loop({
        ...HELD,
        policy_revision: 2,
        checks: [CHECKED],
      } as Partial<LoopView>),
    confirm: async (action: string, object: string) => {
      asked.push(`${action} ${object}`);
      return "proof-1";
    },
    releaseLoop: async (input: unknown) => {
      sent.push(input);
    },
  });
  await settle();
  await click("release", "loop-1");
  assert.deepEqual([asked, sent], [[], []]);
  assert.match(page.textContent, /Enter the reason/);
  const field = at("field-release-reason-loop-1")!;
  field.value = "Lab check";
  field.dispatchEvent({ type: "input" } as never);
  await click("release", "loop-1");
  assert.deepEqual(asked, ["loop.release loop/loop-1"]);
  assert.deepEqual(sent, [
    {
      loop_id: "loop-1",
      version: loop().loop_version,
      key: "key-1",
      body: {
        released_at: new Date(START).toISOString(),
        policy_revision: 2,
        readings: ["reading-1"],
        proof_id: "proof-1",
        reason: "lab_check",
      },
    },
  ]);
  // It says what was accepted. What the water is now stands beside the loop.
  assert.match(
    page.textContent,
    /The release of water loop loop-1 was accepted/,
  );
  assert.doesNotMatch(page.textContent, /is released/);
});

test("nothing is released without a proof, a policy or every reading", async () => {
  for (const [change, words] of [
    [{ policy_revision: null }, /has not approved/],
    [
      { checks: [{ ...CHECKED, reading_id: null, value: null }] },
      /no acceptable/,
    ],
    [{}, /was not confirmed/],
  ] as const) {
    let sent = 0;
    const { at, click, page } = setup({
      readLoop: async () =>
        loop({
          ...{ policy_revision: 2, checks: [CHECKED] },
          ...change,
        } as Partial<LoopView>),
      confirm: () => Promise.reject(new Error("closed")),
      releaseLoop: async () => {
        sent++;
      },
    });
    await settle();
    const field = at("field-release-reason-loop-1")!;
    field.value = "x";
    field.dispatchEvent({ type: "input" } as never);
    await click("release", "loop-1");
    assert.equal(sent, 0);
    assert.match(page.textContent, words);
  }
  const nurse = setup({}, ["loop.release"]);
  await settle();
  assert.equal(nurse.at("release"), null);
});

// Every permission to start goes at once, and stays away until the next look.
async function takesBack(answer: () => Promise<unknown>) {
  const slow = later<LoopView>();
  let looks = 0;
  const { at, click, type } = setup({
    readLoop: () => (++looks === 1 ? Promise.resolve(loop()) : slow.promise),
    recordReading: answer,
  });
  await settle();
  assert.ok(at("start", "allowed"));
  type("meter", "11111111-1111-4111-8111-111111111111");
  type("value", "900");
  type("unit", "ppm");
  await click("save-reading");
  assert.equal(at("start", "allowed"), null);
  assert.ok(at("centre-unknown"));
}

test("a reading above the limit takes back the permission to start", () =>
  takesBack(async () => ({ review: null, held: true })));

test("a reading that cannot be used takes back the permission to start", () =>
  takesBack(async () => ({ review: "wrong_unit", held: false })));

test("a reading without an answer takes back the permission to start", () =>
  takesBack(() => Promise.reject(new Error("lost"))));

test("staff numbers, kit and owners stay with their own shift", async () => {
  const sent: { shift_code: string; body: Record<string, unknown> }[] = [];
  const { at, click, type } = setup({
    readShift: async ({ shift_code }: { shift_code: string }) =>
      shift({ shift_code, gaps: ["staff_unknown"] }),
    recordShiftCheck: async (input: (typeof sent)[number]) => {
      sent.push(input);
      return { shift: shift() };
    },
  });
  await settle();
  type("present", "3");
  type("needed", "3");
  type("shift", "PM");
  await settle();
  assert.equal(at("field-present")!.value, "");
  assert.ok(at("gap", "staff_unknown/unowned"));
  await click("save-shift");
  assert.equal(sent.length, 0);
  type("shift", "AM");
  await settle();
  assert.equal(at("field-present")!.value, "3");
});

test("an earlier entry never replaces a handover that somebody saved since", async () => {
  let revision = 2;
  const sent: { body: { previous_revision: number } }[] = [];
  const { at, click, type, pass } = setup({
    readShift: async () => shift({ gaps: [], revision }),
    recordShiftCheck: async (input: (typeof sent)[number]) => {
      sent.push(input);
      return { shift: shift({ gaps: [], revision: 4 }) };
    },
  });
  await settle();
  type("present", "3");
  type("needed", "3");
  revision = 3;
  await pass(10);
  assert.match(at("shift-changed")!.textContent, /saved this shift/);
  assert.equal(at("save-shift")!.disabled, true);
  // Whoever has looked at the new one can still decide to use the entries.
  await click("shift-keep");
  await click("save-shift");
  assert.equal(sent[0]?.body.previous_revision, 3);
  // Their own saved check is no change by somebody else.
  revision = 4;
  await pass(10);
  assert.equal(at("shift-changed"), null);
});

test("a task names whom it is about", async () => {
  const task = (id: string, subject_ref: string | null) => ({
    task_id: id,
    kind: "clinical" as const,
    reason: "call_family",
    subject_ref,
    owner_id: "somebody",
    due_at: "2026-12-02T07:00:00Z",
    opened_at: "2026-12-01T06:00:00Z",
  });
  const { at } = setup({
    readShift: async () =>
      shift({ gaps: [], tasks: [task("a", "PAT-1"), task("b", "PAT-2")] }),
  });
  await settle();
  assert.match(at("task", "a")!.textContent, /About PAT-1/);
  assert.match(at("task", "b")!.textContent, /About PAT-2/);
});

test("a reading becomes too old while the page stays open", async () => {
  let minutes = 0;
  const { at, pass } = setup({
    readLoop: async () =>
      loop({
        checked_at: new Date(START + minutes * 60_000).toISOString(),
        checks: [CHECKED],
      }),
  });
  await settle();
  assert.ok(at("check", "tds/read"));
  assert.ok(at("start", "allowed"));
  minutes = 31;
  await pass(31 * 60);
  assert.ok(at("check", "tds/old"));
  // The server refuses a start by now, whatever its last answer said.
  assert.ok(at("start", "blocked"));
});

test("an outage without an answer takes back the permission to start", async () => {
  const slow = later<LoopView>();
  let looks = 0;
  const { at, click, type } = setup({
    readLoop: () => (++looks === 1 ? Promise.resolve(loop()) : slow.promise),
    openOutage: () => Promise.reject(new Error("lost")),
  });
  await settle();
  assert.ok(at("start", "allowed"));
  type("asset", "chair");
  type("station", "station-1");
  type("reason", "broken");
  type("due-fault", DUE);
  await click("owner-me", "fault");
  await click("save-fault");
  assert.equal(at("start", "allowed"), null);
});

test("a loop with a reading that became too old is not called released", async () => {
  let minutes = 0;
  const { at, pass } = setup({
    readLoop: async () =>
      loop({
        checked_at: new Date(START + minutes * 60_000).toISOString(),
        checks: [CHECKED],
      }),
  });
  await settle();
  assert.ok(at("loop", "loop-1/released"));
  minutes = 31;
  await pass(31 * 60);
  assert.equal(at("loop", "loop-1/released"), null);
  assert.ok(at("loop", "loop-1/stale"));
});

test("the age of a reading does not depend on the clock of the tablet", async () => {
  // The tablet is five minutes slow. The server looked five seconds before the end.
  const { at, pass } = setup({
    readLoop: async () =>
      loop({
        checked_at: new Date(START + 5 * 60_000).toISOString(),
        checks: [
          {
            ...CHECKED,
            captured_at: new Date(
              START + 5 * 60_000 - 30 * 60_000 + 5_000,
            ).toISOString(),
          },
        ],
      } as Partial<LoopView>),
  });
  await settle();
  assert.ok(at("start", "allowed"));
  // No other look has come back yet.
  await pass(6, 1_000);
  assert.ok(at("start", "blocked"));
  assert.ok(at("loop", "loop-1/stale"));
});

test("an open fault stops its station, whichever answer knows it", async () => {
  const { at } = setup({
    // The stations were read just before the fault was opened.
    readOutages: async () => ({
      faults: [
        {
          fault_id: "f",
          asset_id: "chair-1",
          station_id: "station-1",
          reason: "leaking",
          owner_id: "somebody",
          due_at: "2026-12-01T18:00:00Z",
          opened_at: "2026-12-01T08:00:00Z",
        },
      ],
    }),
  });
  await settle();
  assert.ok(at("fault", "f"));
  assert.equal(at("start", "allowed"), null);
  assert.ok(at("start", "blocked"));
});

const OWNED = {
  task_id: "t",
  kind: "gap",
  reason: "kits_short",
  subject_ref: null,
  owner_id: "gone",
  due_at: "2026-12-01T12:00:00Z",
  opened_at: "2026-12-01T06:00:00Z",
} as const;

test("a gap gets another owner when the last one no longer works here", async () => {
  const saved: { body: { tasks: { owner_id: string }[] } }[] = [];
  const { at, click, type } = setup({
    readShift: async () => shift({ gaps: ["kits_short"], tasks: [OWNED] }),
    recordShiftCheck: async (input: (typeof saved)[number]) => {
      saved.push(input);
      if (saved.length === 1)
        throw {
          status: 422,
          detail: {
            code: "owner_required",
            retry: "never",
            fields: ["kits_short"],
          },
        };
      return { shift: shift() };
    },
  });
  await settle();
  type("present", "3");
  type("needed", "3");
  await click("save-shift");
  // The answer says which one, so there is somewhere to enter it.
  assert.ok(at("field-owner-kits_short"));
  await click("owner-me", "kits_short");
  type("due-kits_short", DUE);
  await click("save-shift");
  assert.deepEqual(
    saved.map((one) => one.body.tasks.map((task) => task.owner_id)),
    [[], ["person-me"]],
  );
  assert.ok(at("saved", "shift"));
});

test("an owned gap can be given to somebody else", async () => {
  const { at, click } = setup({
    readShift: async () => shift({ gaps: ["kits_short"], tasks: [OWNED] }),
  });
  await settle();
  assert.equal(at("field-owner-kits_short"), null);
  await click("another-owner", "kits_short");
  assert.ok(at("field-owner-kits_short"));
  await click("another-owner", "kits_short");
  assert.equal(at("field-owner-kits_short"), null);
});

test("a repeated handover does not take over what a colleague saved since", async () => {
  let current = shift({ gaps: [] });
  let sent = 0;
  const { at, click, type, pass } = setup({
    readShift: async () => current,
    recordShiftCheck: async () => {
      if (++sent === 1) throw new Error("Connection lost");
      // Ours was number 3. A colleague saved number 4 before we asked again.
      current = shift({ gaps: [], revision: 4 });
      return { shift: current };
    },
  });
  await settle();
  type("present", "3");
  type("needed", "3");
  await click("save-shift");
  await click("retry", "shift");
  await pass(10);
  assert.equal(sent, 2);
  assert.ok(at("shift-changed"));
  assert.equal(at("save-shift")!.disabled, true);
});

test("the handover is for the day at the centre, not the day of the tablet", async () => {
  const asked: string[] = [];
  const { at, type } = setup({
    initialServiceDate: undefined,
    readStations: async () => ({
      stations: [STATION],
      service_date: "2026-12-02",
    }),
    readShift: async ({ service_date }: { service_date: string }) => {
      asked.push(service_date);
      return shift({ service_date });
    },
  });
  await settle();
  assert.equal(at("field-date")!.value, "2026-12-02");
  assert.equal(asked.at(-1), "2026-12-02");
  assert.ok(at("save-shift"));
  // Somebody who chooses another day keeps it.
  type("date", "2026-12-01");
  await settle();
  assert.equal(asked.at(-1), "2026-12-01");
  assert.equal(at("field-date")!.value, "2026-12-01");
});

test("a clock that goes back makes no reading younger", async () => {
  const steady = performance.now.bind(performance);
  try {
    let looks = 0;
    const { at, pass } = setup({
      readLoop: async () => {
        if (++looks > 1) return new Promise<LoopView>(() => {});
        return loop({
          checks: [
            {
              ...CHECKED,
              captured_at: new Date(START - 30 * 60_000 + 5_000).toISOString(),
            },
          ],
        } as Partial<LoopView>);
      },
    });
    await settle();
    assert.ok(at("start", "allowed"));
    performance.now = () => steady() + 6_000;
    await pass(-300, 1_000);
    assert.ok(at("start", "blocked"));
    assert.ok(at("loop", "loop-1/stale"));
    performance.now = () => steady() + 60_000;
    await pass(1, 1_000);
    assert.ok(at("centre-unknown"));
  } finally {
    performance.now = steady;
  }
});

test("without the day of the centre, somebody has to confirm the day", async () => {
  const saved: { service_date: string }[] = [];
  // A manager reads no stations, and only these come with the day.
  const { at, click, type } = setup(
    {
      initialServiceDate: undefined,
      readShift: async () => shift({ gaps: [] }),
      recordShiftCheck: async (input: { service_date: string }) => {
        saved.push(input);
        return { shift: shift() };
      },
    },
    ["station.read"],
  );
  await settle();
  type("present", "3");
  type("needed", "3");
  await settle();
  assert.equal(at("save-shift")!.disabled, true);
  await click("day-right");
  assert.equal(at("day-right"), null);
  await click("save-shift");
  assert.equal(saved.length, 1);
});

test("a kit that a colleague chose is shown before it is replaced", async () => {
  let current = shift({ gaps: [], revision: 2 });
  const kit = (id: string) => ({ recipe_id: id, code: id, revision: 1 });
  const { at, page, type, pass } = setup({
    readKits: async () => ({ kits: [kit("KIT-A"), kit("KIT-B")] }),
    readShift: async ({ recipe_id }: { recipe_id: string | null }) => ({
      ...current,
      recipe_id: recipe_id ?? current.recipe_id,
    }),
  });
  await settle();
  type("recipe", "KIT-A");
  await settle();
  current = shift({ gaps: [], revision: 3, recipe_id: "KIT-B" });
  await pass(10);
  assert.match(at("shift-changed")!.textContent, /KIT-B/);
  assert.match(page.textContent, /My entries still hold/);
});

test("a release ends on screen when the server said it would", async () => {
  // The device of the loop was last heard some time ago. Then all connections hang.
  const cases: Changes[] = [
    {
      readStations: async () => ({
        stations: [{ ...STATION, ready_for_seconds: 2 }],
      }),
    },
    { readLoop: async () => loop({ ready_for_seconds: 2 }) },
  ];
  for (const changes of cases) {
    const { at, pass } = setup(changes);
    await settle();
    assert.ok(at("start", "allowed"));
    await pass(1, 1_000);
    assert.ok(at("start", "allowed"));
    await pass(2, 1_000);
    assert.ok(at("start", "blocked"));
    if (changes.readLoop) assert.equal(at("loop", "loop-1/released"), null);
  }
});

test("a station that is being reported broken cannot start meanwhile", async () => {
  const answer = later<unknown>();
  const { at, click, type, pass } = setup({
    openOutage: () => answer.promise,
  });
  await settle();
  type("asset", "chair");
  type("station", "station-1");
  type("reason", "broken");
  type("due-fault", DUE);
  await click("owner-me", "fault");
  assert.ok(at("start", "allowed"));
  await click("save-fault");
  assert.ok(at("start", "blocked"));
  // The server does not know it yet, whatever it says about the station.
  await pass(10);
  assert.ok(at("start", "blocked"));
  answer.reject({ status: 422, detail: { code: "unknown_owner" } });
  await settle();
  assert.ok(at("start", "allowed"));
});

test("a reading on its way stops a start until its answer is known", async () => {
  const answer = later<unknown>();
  const { at, click, type, pass } = setup({
    recordReading: () => answer.promise,
  });
  await settle();
  type("meter", "11111111-1111-4111-8111-111111111111");
  type("value", "900");
  type("unit", "ppm");
  await click("save-reading");
  await pass(10);
  assert.ok(at("start", "blocked"));
  answer.resolve({ review: null, held: false });
  await settle();
  assert.ok(at("start", "allowed"));
});

test("a reading without an answer may have stopped the loop already", async () => {
  const { at, click, type } = setup({
    recordReading: async () => ({ saved_here: true }),
  });
  await settle();
  type("meter", "11111111-1111-4111-8111-111111111111");
  type("value", "900");
  type("unit", "ppm");
  await click("save-reading");
  const text = at("saved", "reading")!.textContent;
  assert.match(text, /not known/);
  assert.match(text, /stop the loop yourself/);
  assert.doesNotMatch(text, /Nobody else can see|no water loop was stopped/);
});

test("no loop shows released while a reading has not reached the server", async () => {
  const answer = later<unknown>();
  let waits = false;
  const { at, click, type, pass } = setup({
    readingsWait: () => waits,
    recordReading: () => answer.promise,
  });
  await settle();
  assert.ok(at("loop", "loop-1/released"));
  type("meter", "11111111-1111-4111-8111-111111111111");
  type("value", "900");
  type("unit", "ppm");
  await click("save-reading");
  assert.equal(at("loop", "loop-1/released"), null);
  waits = true;
  answer.resolve({ saved_here: true });
  await settle();
  // The server answers looks again, but does not know this reading yet.
  await pass(10);
  assert.equal(at("loop", "loop-1/released"), null);
  assert.ok(at("loop", "loop-1/unknown"));
  waits = false;
  await pass(10);
  assert.ok(at("loop", "loop-1/released"));
});

test("no release is decided while a reading waits on this tablet", async () => {
  let waits = true;
  const asked: string[] = [];
  const sent: unknown[] = [];
  const { at, click, type, pass, page } = setup({
    readingsWait: () => waits,
    readLoop: async () =>
      loop({
        ...HELD,
        policy_revision: 2,
        checks: [CHECKED],
      } as Partial<LoopView>),
    confirm: async (action: string) => {
      asked.push(action);
      // The next reading is saved while the second factor is confirmed.
      waits = true;
      return "proof-1";
    },
    releaseLoop: async (input: unknown) => sent.push(input),
  });
  await settle();
  type("release-reason-loop-1", "Lab check");
  assert.equal(at("release", "loop-1")!.disabled, true);
  await click("release", "loop-1");
  assert.deepEqual(asked, []);
  waits = false;
  await pass(10);
  await click("release", "loop-1");
  assert.deepEqual([asked.length, sent.length], [1, 0]);
  assert.match(page.textContent, /may wait on this tablet/);
});

test("a look that began before a stop was seen never ends it", async () => {
  const closed = { ...STATION, out_of_service: true };
  const kinds: [string, [unknown, LoopView], RegExp][] = [
    ["hold", [STATION, HELD], /./],
    ["outage", [closed, loop()], /Out of service/],
  ];
  for (const [name, [stopped, water], text] of kinds)
    for (const stopFirst of [true, false]) {
      // The look that was asked first is read last, and arrives in any order.
      const [older, newer] = [later<LoopView>(), later<LoopView>()];
      let looks = 0;
      // In the order in which they are read.
      const loops = stopFirst
        ? [loop(), water, loop()]
        : [loop(), loop(), water];
      const { at, page, pass } = setup({
        readStations: async () => {
          const mine = looks++;
          await [null, older.promise, newer.promise][mine];
          return { stations: [mine === 1 ? stopped : STATION] };
        },
        readLoop: () =>
          Promise.resolve(loops.shift() ?? new Promise<LoopView>(() => {})),
      });
      await settle();
      await pass(10);
      await pass(10);
      if (stopFirst) older.resolve(water);
      else newer.resolve(loop());
      await settle();
      if (stopFirst) assert.match(page.textContent, text);
      if (stopFirst) newer.resolve(loop());
      else older.resolve(water);
      await settle();
      assert.equal(at("start", "allowed"), null, `${name} ${stopFirst}`);
      // Only a look that began after it was seen can end it, and it is on its way.
      assert.equal(looks, 4);
    }
});

test("an answer that is not used still stops the stations it stops", async () => {
  const second = { ...STATION, station_id: "station-2", loop_id: "loop-2" };
  const closed = { out_of_service: true };
  // Two looks overlap, and each one knows of another outage.
  const [older, newer] = [later<unknown>(), later<unknown>()];
  let looks = 0;
  const one = setup({
    readStations: () =>
      [
        Promise.resolve({ stations: [STATION, second] }),
        older.promise,
        newer.promise,
      ][looks++] ?? new Promise(() => {}),
  });
  await settle();
  await one.pass(10);
  await one.pass(10);
  older.resolve({ stations: [{ ...STATION, ...closed }, second] });
  await settle();
  assert.ok(one.at("start", "allowed"));
  newer.resolve({ stations: [STATION, { ...second, ...closed }] });
  await settle();
  assert.equal(one.at("start", "allowed"), null);

  // The handover changes while a look asks for its kit, and the next look hangs.
  let hold = false;
  let reads = 0;
  const two = setup({
    readKits: async () => ({
      kits: [{ recipe_id: "KIT-A", code: "KIT-A", revision: 1 }],
    }),
    readLoop: () => {
      if (hold && ++reads > 1) return new Promise(() => {});
      return Promise.resolve(hold ? HELD : loop());
    },
    readShift: async ({ recipe_id }: { recipe_id: string | null }) =>
      shift({ gaps: [], revision: hold ? (recipe_id ? 3 : 4) : 2, recipe_id }),
  });
  await settle();
  two.type("recipe", "KIT-A");
  await settle();
  assert.ok(two.at("start", "allowed"));
  hold = true;
  await two.pass(10);
  assert.equal(two.at("start", "allowed"), null);
});

test("a stop counts as soon as it is read, whatever else is still asked", async () => {
  const never = new Promise<never>(() => {});
  // The saved kit, the handover and the other loop each hang for once.
  const hangs: [string, Changes][] = [
    [
      "saved kit",
      {
        readShift: ({ recipe_id }: { recipe_id: string | null }) =>
          recipe_id || !stopped
            ? Promise.resolve(shift({ gaps: [], revision: stopped ? 3 : 2 }))
            : never,
      },
    ],
    [
      "handover",
      { readShift: () => (stopped ? never : Promise.resolve(shift())) },
    ],
  ];
  let stopped = false;
  for (const [name, changes] of hangs) {
    stopped = false;
    const { at, pass, type } = setup({
      readKits: async () => ({
        kits: [{ recipe_id: "KIT-A", code: "KIT-A", revision: 1 }],
      }),
      readStations: async () => ({
        stations: [{ ...STATION, ...(stopped ? { readiness: "held" } : {}) }],
      }),
      readLoop: async () => (stopped ? HELD : loop()),
      ...changes,
    });
    await settle();
    type("recipe", "KIT-A");
    await settle();
    assert.ok(at("start", "allowed"), name);
    stopped = true;
    await pass(10);
    assert.equal(at("start", "allowed"), null, name);
  }
});

test("a hold is seen although its station is stopped already", async () => {
  const closed = { ...STATION, out_of_service: true };
  const [older, newer] = [later<LoopView>(), later<LoopView>()];
  let reads = 0;
  const { at, pass } = setup({
    readStations: async () => ({ stations: [closed] }),
    readLoop: () =>
      [
        Promise.resolve(loop()),
        older.promise,
        newer.promise,
        Promise.resolve(HELD),
      ][reads++] ?? new Promise(() => {}),
  });
  await settle();
  await pass(10);
  await pass(10);
  newer.resolve(loop());
  await settle();
  assert.ok(at("loop", "loop-1/released"));
  older.resolve(HELD);
  await settle();
  assert.equal(at("loop", "loop-1/released"), null);
  assert.ok(at("loop", "loop-1/held"));
});

test("a reading that another window sent counts between two seconds too", async () => {
  let waits = false;
  let moved = () => {};
  let reads = 0;
  const { at } = setup({
    readingsWait: () => waits,
    watchHere: (act: () => void) => ((moved = act), () => {}),
    readLoop: () =>
      ++reads === 1 ? Promise.resolve(loop()) : new Promise(() => {}),
  });
  await settle();
  assert.ok(at("start", "allowed"));
  waits = true;
  moved();
  waits = false;
  moved();
  await settle();
  assert.equal(at("start", "allowed"), null);
  assert.equal(reads, 2);
});

test("a stop in the handover answer allows nothing until the next look", async () => {
  const stop = { loop_id: "loop-1", version: 3, readiness: "held" as const };
  let held = false;
  let looks = 0;
  const { at, pass } = setup({
    readStations: async () => {
      looks += 1;
      return { stations: [STATION] };
    },
    // The hold began after the loop was read and before the handover was.
    readShift: async () => shift({ loops: held ? [stop] : [] }),
  });
  await settle();
  assert.ok(at("start", "allowed"));
  held = true;
  await pass(10);
  assert.equal(at("start", "allowed"), null);
  assert.equal(at("loop", "loop-1/released"), null);
  // It asks once more at once, and then with the usual pause.
  assert.equal(looks, 3);
  held = false;
  await pass(10);
  assert.ok(at("start", "allowed"));
});

test("a hold is told apart from water that is only out of date", async () => {
  const [older, newer] = [later<LoopView>(), later<LoopView>()];
  const stale = loop({ readiness: "stale" });
  let reads = 0;
  const { at, pass } = setup({
    readLoop: () =>
      [
        Promise.resolve(stale),
        older.promise,
        newer.promise,
        Promise.resolve(HELD),
      ][reads++] ?? new Promise(() => {}),
  });
  await settle();
  await pass(10);
  await pass(10);
  newer.resolve(stale);
  await settle();
  older.resolve(HELD);
  await settle();
  assert.ok(at("loop", "loop-1/held"));
});

test("a loop with an open hold is never called released", async () => {
  const { at } = setup({ readLoop: async () => loop({ holds: HELD.holds }) });
  await settle();
  assert.ok(at("loop", "loop-1/held"));
});

test("a hold in the handover answer is not lost behind another problem", async () => {
  const stop = { loop_id: "loop-1", version: 3, readiness: "held" as const };
  // The day of the tablet is corrected, and the look for the right day hangs.
  let days = 0;
  const wrong = setup({
    initialServiceDate: undefined,
    now: () => START,
    readStations: () =>
      ++days === 1
        ? Promise.resolve({ stations: [STATION], service_date: "2026-12-02" })
        : new Promise(() => {}),
    readShift: async () => shift({ loops: [stop] }),
  });
  await settle();
  assert.equal(wrong.at("start", "allowed"), null);
  assert.equal(wrong.at("loop", "loop-1/released"), null);

  // The loop was read as out of date, just before the hold.
  let looks = 0;
  const stale = setup({
    readLoop: async () => (++looks === 1 ? loop({ readiness: "stale" }) : HELD),
    readShift: async () => shift({ loops: [stop] }),
  });
  await settle();
  assert.equal(looks, 2);
  assert.ok(stale.at("loop", "loop-1/held"));
});

test("a hold and its patients are shown before the rest of the look ends", async () => {
  const never = new Promise<never>(() => {});
  const running = [
    {
      session_id: "s",
      source_booking_id: "B-1",
      patient_ref: "PAT-1",
      station_id: "station-1",
    },
  ];
  // Also when the last look only knew that the water is out of date.
  for (const first of [loop(), loop({ readiness: "stale" }), null]) {
    let looks = first ? 0 : 1;
    const { at, pass } = setup({
      readLoop: async () => (looks++ ? { ...HELD, running } : first!),
      readShift: () => (looks > 1 ? never : Promise.resolve(shift())),
      ...(first ? {} : { readShift: () => never }),
    });
    await settle();
    if (first) await pass(10);
    assert.ok(at("hold", "loop-1"));
    assert.ok(at("on-loop", "B-1"));
  }
});

test("a hold that only the stations know is told apart from old water", async () => {
  const never = new Promise<never>(() => {});
  let held = false;
  const { at, page, pass } = setup({
    readStations: async () => ({
      stations: [{ ...STATION, readiness: held ? "held" : "stale" }],
    }),
    readLoop: () =>
      held ? never : Promise.resolve(loop({ readiness: "stale" })),
  });
  await settle();
  held = true;
  await pass(10);
  assert.ok(at("centre-unknown"));
  assert.match(page.textContent, /Something changed that can stop a start/);
});

test("a kit that is not offered any more is decided before the handover", async () => {
  const saved: { body: { recipe_id: string } }[] = [];
  const { page, click, type } = setup({
    readKits: async () => ({
      kits: [{ recipe_id: "REV-2", code: "HD", revision: 2 }],
    }),
    readShift: async () => shift({ gaps: [], recipe_id: "REV-1" }),
    recordShiftCheck: async (input: (typeof saved)[number]) => {
      saved.push(input);
      return { shift: shift({ gaps: [], revision: 3, recipe_id: "REV-2" }) };
    },
  });
  await settle();
  assert.match(page.textContent, /older revision/);
  type("present", "3");
  type("needed", "3");
  await click("save-shift");
  assert.equal(saved.length, 0);
  type("recipe", "REV-2");
  await settle();
  await click("save-shift");
  assert.equal(saved[0]!.body.recipe_id, "REV-2");
});

test("an own handover is not called the work of somebody else", async () => {
  let looks = 0;
  const { at, click, type, page } = setup({
    readKits: async () => ({
      kits: [{ recipe_id: "KIT-A", code: "KIT-A", revision: 1 }],
    }),
    readShift: async ({ recipe_id }: { recipe_id: string | null }) => {
      if (++looks > 2) return new Promise<never>(() => {});
      return shift({ gaps: [], recipe_id });
    },
  });
  await settle();
  type("recipe", "KIT-A");
  await settle();
  type("present", "3");
  type("needed", "3");
  await click("save-shift");
  assert.match(page.textContent, /Handed over/);
  assert.equal(at("shift-changed"), null);
  assert.equal(at("save-shift")!.disabled, true);
});

test("a saved kit is not carried on before the kits were read", async () => {
  const saved: unknown[] = [];
  let online = false;
  const { at, page, click, type, pass } = setup({
    readKits: async () => {
      if (!online) throw new Error("Connection lost");
      return { kits: [{ recipe_id: "REV-1", code: "HD", revision: 1 }] };
    },
    readShift: async () => shift({ gaps: [], recipe_id: "REV-1" }),
    recordShiftCheck: async (input: unknown) => {
      saved.push(input);
      return { shift: shift() };
    },
  });
  await settle();
  type("present", "3");
  type("needed", "3");
  assert.equal(at("save-shift")!.disabled, true);
  assert.match(page.textContent, /kits could not be read/);
  online = true;
  await pass(10);
  assert.equal(at("save-shift")!.disabled, false);
  // A saved kit can be replaced by another one only, so nothing else is offered.
  assert.doesNotMatch(page.textContent, /Not chosen/);
  await click("save-shift");
  assert.equal(saved.length, 1);
});

test("the newest answer about a hold stays, whichever comes last", async () => {
  const hold = (at: string, patients: string[]): LoopView => ({
    ...HELD,
    checked_at: at,
    running: patients.map((patient_ref) => ({
      session_id: patient_ref,
      source_booking_id: `B-${patient_ref}`,
      patient_ref,
      station_id: "station-1",
    })),
  });
  const [older, newer] = [later<LoopView>(), later<LoopView>()];
  for (const last of ["older", "newer"]) {
    const [one, two] = last === "older" ? [older, newer] : [newer, older];
    let reads = 0;
    const { at, pass } = setup({
      readLoop: () =>
        [Promise.resolve(loop()), older.promise, newer.promise][reads++] ??
        new Promise(() => {}),
    });
    await settle();
    await pass(10);
    await pass(10);
    two.resolve(hold("2026-12-01T08:00:30Z", ["NOW"]));
    await settle();
    one.resolve(hold("2026-12-01T08:00:10Z", []));
    await settle();
    assert.ok(at("on-loop", "B-NOW"), last);
    [older, newer].forEach((each) => Object.assign(each, later<LoopView>()));
  }
});

test("a kit that gets a newer revision while the page is open is noticed", async () => {
  let recipe_id = "REV-1";
  const { at, page, pass } = setup({
    readKits: async () => ({ kits: [{ recipe_id, code: "HD", revision: 1 }] }),
    readShift: async () => shift({ gaps: [], recipe_id: "REV-1" }),
  });
  await settle();
  assert.equal(at("save-shift")!.disabled, false);
  recipe_id = "REV-2";
  for (let n = 0; n < 6; n++) await pass(10);
  assert.equal(at("save-shift")!.disabled, true);
  assert.match(page.textContent, /older revision/);
});

test("a kit is not trusted any more once the kits could not be read again", async () => {
  let answer = async (): Promise<unknown> => ({
    kits: [{ recipe_id: "REV-1", code: "HD", revision: 1 }],
  });
  for (const fails of [true, false]) {
    const good = answer;
    const { at, page, pass, type } = setup({
      readKits: () => answer(),
      readShift: async () => shift({ gaps: [], recipe_id: "REV-1" }),
    });
    await settle();
    type("present", "3");
    type("needed", "3");
    assert.equal(at("save-shift")!.disabled, false);
    answer = () =>
      fails ? Promise.reject(new Error("lost")) : new Promise(() => {});
    for (let n = 0; n < 9; n++) await pass(10);
    await pass(1, 1000);
    assert.equal(at("save-shift")!.disabled, true, String(fails));
    assert.match(page.textContent, /kits could not be read/);
    answer = good;
    await pass(10);
    assert.equal(at("save-shift")!.disabled, false, String(fails));
  }
});

test("a hold that another look has read is not ended by an earlier one", async () => {
  const slow = later<{ faults: never[] }>();
  const handover = later<ShiftReadiness>();
  const next = later<LoopView>();
  const held = {
    ...HELD,
    running: [
      {
        session_id: "S",
        source_booking_id: "B-1",
        patient_ref: "P-1",
        station_id: "station-1",
      },
    ],
  };
  let looks = 0;
  let water = loop();
  const { at, pass } = setup({
    readLoop: () => (looks === 4 ? next.promise : Promise.resolve(water)),
    readOutages: () =>
      ++looks === 3 ? slow.promise : Promise.resolve({ faults: [] }),
    readShift: () => (looks === 2 ? handover.promise : shift()),
  });
  await settle();
  await pass(10);
  water = held;
  await pass(10);
  assert.ok(at("on-loop", "B-1"));
  // The second look read the water before the hold, and its handover after it.
  handover.resolve(
    shift({ loops: [{ loop_id: "loop-1", version: 3, readiness: "held" }] }),
  );
  await settle();
  assert.ok(at("on-loop", "B-1"));
  assert.ok(at("hold", "loop-1"));
  assert.equal(at("start", "allowed"), null);
  // Only a look that began later can say that it was released.
  water = loop();
  await pass(10);
  next.resolve(water);
  await settle();
  assert.equal(at("hold", "loop-1"), null);
  assert.ok(at("start", "allowed"));
});

test("a superseded kit is replaced before a handover, also by somebody who sees no kits", async () => {
  const saved: { body: { recipe_id: string } }[] = [];
  const { at, page, type, click } = setup(
    {
      readShift: async ({ recipe_id }: { recipe_id: string | null }) =>
        recipe_id === "REV-2"
          ? shift({ gaps: ["kits_short"], recipe_id })
          : shift({
              gaps: [],
              recipe_id: "REV-1",
              newer_recipe_id: "REV-2",
            }),
      recordShiftCheck: async (input: (typeof saved)[number]) => {
        saved.push(input);
        return { shift: shift() };
      },
    },
    ["session.record_use"],
  );
  await settle();
  type("present", "3");
  type("needed", "3");
  assert.equal(at("save-shift")!.disabled, true);
  assert.match(page.textContent, /newer revision/);
  await click("newer-kit");
  // Its own amounts count now.
  assert.ok(at("gap", "kits_short/unowned"));
  assert.equal(at("save-shift")!.disabled, false);
  type("owner-kits_short", "person-me");
  type("due-kits_short", DUE);
  await click("save-shift");
  assert.equal(saved[0]!.body.recipe_id, "REV-2");
});

test("a kit that a colleague saved since is not replaced by a manager's older choice", async () => {
  const saved: { body: { recipe_id: string } }[] = [];
  let theirs = { revision: 2, recipe_id: "A-1", newer_recipe_id: "A-2" } as {
    revision: number;
    recipe_id: string;
    newer_recipe_id?: string;
  };
  const { type, click, pass } = setup(
    {
      readShift: async ({ recipe_id }: { recipe_id: string | null }) =>
        recipe_id
          ? shift({ gaps: [], revision: theirs.revision, recipe_id })
          : shift({ gaps: [], ...theirs }),
      recordShiftCheck: async (input: (typeof saved)[number]) => {
        saved.push(input);
        return { shift: shift() };
      },
    },
    ["session.record_use"],
  );
  await settle();
  type("present", "3");
  type("needed", "3");
  await click("newer-kit");
  theirs = { revision: 3, recipe_id: "B-1" };
  await pass(10);
  await click("shift-keep");
  await click("save-shift");
  assert.equal(saved[0]!.body.recipe_id, "B-1");
});

test("each loop is released with its own reason", async () => {
  const sent: { loop_id: string; body: { reason: string } }[] = [];
  const { type, click } = setup({
    readStations: async () => ({
      stations: [
        STATION,
        { ...STATION, station_id: "station-2", loop_id: "loop-2" },
      ],
    }),
    readLoop: async ({ loop_id }: { loop_id: string }) =>
      loop({
        ...HELD,
        loop_id,
        policy_revision: 2,
        checks: [CHECKED],
      } as Partial<LoopView>),
    releaseLoop: async (input: (typeof sent)[number]) => {
      sent.push(input);
    },
  });
  await settle();
  type("release-reason-loop-1", "Lab check");
  type("release-reason-loop-2", "Filter changed");
  await click("release", "loop-1");
  await click("release", "loop-2");
  assert.deepEqual(
    sent.map((one) => [one.loop_id, one.body.reason]),
    [
      ["loop-1", "lab_check"],
      ["loop-2", "filter_changed"],
    ],
  );
});

test("a reading names the stops that were known when its value was typed", async () => {
  const bodies: { captured_at: string; known_holds?: string[] }[] = [];
  let last = "hold-1";
  const { click, type, pass } = setup({
    readStations: async () => ({
      stations: [
        STATION,
        { ...STATION, station_id: "s-2", loop_id: "loop-2" },
        { ...STATION, station_id: "s-3", loop_id: "loop-3" },
      ],
    }),
    readLoop: async ({ loop_id }: { loop_id: string }) =>
      loop({
        loop_id,
        ...(loop_id === "loop-1" && { last_hold_id: last }),
        ...(loop_id === "loop-2" && { last_hold_id: "other" }),
      }),
    recordReading: async ({ body }: { body: (typeof bodies)[number] }) => {
      bodies.push(body);
      return { review: null, held: false };
    },
  });
  await settle();
  const fill = (value: string) => {
    type("meter", "11111111-1111-4111-8111-111111111111");
    type("value", value);
    type("unit", "ppm");
  };
  fill("0.4");
  // It was read off the meter before this stop, and a space does not change that.
  last = "hold-2";
  await pass(120);
  type("value", "0.40 ");
  await click("save-reading");
  await settle();
  fill("0.4");
  await click("save-reading");
  // The time is the one of the value, too, and not of the button.
  const [early, late] = bodies.map((one) => Date.parse(one.captured_at));
  assert.ok(late! - early! >= 120_000);
  assert.deepEqual(
    bodies.map((one) => one.known_holds),
    [
      ["hold-1", "other"],
      ["hold-2", "other"],
    ],
  );
});

test("a reading names no stop that nobody told it", async () => {
  const bodies: object[] = [];
  const { click, type } = setup({
    recordReading: async ({ body }: { body: object }) => {
      bodies.push(body);
      return { review: null, held: false };
    },
  });
  await settle();
  type("meter", "11111111-1111-4111-8111-111111111111");
  type("value", "0.4");
  type("unit", "ppm");
  await click("save-reading");
  assert.equal(bodies.length, 1);
  assert.ok(!("known_holds" in bodies[0]!));
});

const ONE = "11111111-1111-4111-8111-111111111111";
const TWO = "22222222-2222-4222-8222-222222222222";

test("another meter needs a value of its own", async () => {
  const bodies: { meter_id: string; captured_at: string }[] = [];
  const { click, type, pass, at } = setup({
    recordReading: async ({ body }: { body: (typeof bodies)[number] }) => {
      bodies.push(body);
      throw { status: 422, detail: { code: "wrong_unit" } };
    },
  });
  await settle();
  type("meter", ONE);
  type("value", "9");
  type("unit", "ppm");
  await click("save-reading");
  await settle();
  await pass(60);
  type("meter", TWO);
  assert.equal(at("field-value")?.value, "");
  type("value", "9");
  await click("save-reading");
  await settle();
  const [one, two] = bodies.map((body) => Date.parse(body.captured_at));
  assert.ok(two! - one! >= 60_000);
});

test("a value typed first goes when the chosen meter is changed", async () => {
  const bodies: { meter_id: string; captured_at: string }[] = [];
  const { click, type, pass, at } = setup({
    recordReading: async ({ body }: { body: (typeof bodies)[number] }) => {
      bodies.push(body);
      throw { status: 422, detail: { code: "wrong_unit" } };
    },
  });
  await settle();
  type("value", "9");
  type("unit", "ppm");
  type("meter", ONE);
  assert.equal(at("field-value")?.value, "9");
  await pass(60);
  type("meter", TWO);
  assert.equal(at("field-value")?.value, "");
  type("value", "9");
  await click("save-reading");
  await settle();
  assert.deepEqual(
    bodies.map((body) => body.meter_id),
    [TWO],
  );
});

test("a meter whose number is typed letter by letter keeps the value", async () => {
  const bodies: { meter_id: string; captured_at: string }[] = [];
  const { click, type, pass, at } = setup({
    recordReading: async ({ body }: { body: (typeof bodies)[number] }) => {
      bodies.push(body);
      throw { status: 422, detail: { code: "wrong_unit" } };
    },
  });
  await settle();
  const letters = (value: string) => {
    for (let n = 1; n <= value.length; n++) type("meter", value.slice(0, n));
  };
  type("value", "9");
  type("unit", "ppm");
  await pass(60);
  letters(ONE);
  assert.equal(at("field-value")?.value, "9");
  await click("save-reading");
  await settle();
  assert.equal(bodies.length, 1);
  // A part of the next number changes nothing yet, and is not sent.
  letters(TWO.slice(0, 20));
  await click("save-reading");
  await settle();
  assert.equal(bodies.length, 1);
  assert.equal(at("field-value")?.value, "9");
  letters(TWO);
  assert.equal(at("field-value")?.value, "");
  type("value", "9");
  await click("save-reading");
  await settle();
  const one = Date.parse(bodies[0]!.captured_at);
  assert.equal(Date.parse(bodies.at(-1)!.captured_at) - one, 60_000);
});

test("the number of a meter counts in every spelling, and only as a whole", async () => {
  const bodies: { meter_id: string }[] = [];
  const { click, type, at } = setup({
    recordReading: async ({ body }: { body: (typeof bodies)[number] }) => {
      bodies.push(body);
      return { review: null, held: false };
    },
  });
  await settle();
  type("meter", ONE);
  type("value", "9");
  type("unit", "ppm");
  type("meter", ONE.toUpperCase());
  assert.equal(at("field-value")?.value, "9");
  type("meter", TWO.replaceAll("-", ""));
  assert.equal(at("field-value")?.value, "");
  type("value", "8");
  type("meter", TWO.slice(0, 30));
  await click("save-reading");
  assert.equal(bodies.length, 0);
  assert.match(at("refused", "reading")!.textContent, /whole number/);
  type("meter", `{${TWO.toUpperCase()}}`);
  assert.equal(at("field-value")?.value, "8");
  await click("save-reading");
  assert.deepEqual(
    bodies.map((body) => body.meter_id),
    [TWO],
  );
});

test("a time that came twice is chosen for its own shift only", async () => {
  const zone = process.env.TZ;
  process.env.TZ = "America/New_York";
  try {
    const sent: { body: { tasks: { due_at: string }[] } }[] = [];
    const { click, type } = setup({
      readShift: async ({ shift_code }: { shift_code: string }) =>
        shift({ shift_code, gaps: ["kits_short"] }),
      recordShiftCheck: async (input: (typeof sent)[number]) => {
        sent.push(input);
        return { shift: shift() };
      },
    });
    await settle();
    const due = "due-kits_short";
    const enter = async (moment: string) => {
      type("present", "3");
      type("needed", "3");
      await settle();
      await click("owner-me", "kits_short");
      type(due, "2026-11-01T01:30");
      type(`which-${due}`, moment);
    };
    await enter("2026-11-01T05:30:00.000Z");
    type("shift", "PM");
    await settle();
    await enter("2026-11-01T06:30:00.000Z");
    type("shift", "AM");
    await settle();
    await click("save-shift");
    assert.equal(sent[0]!.body.tasks[0]!.due_at, "2026-11-01T05:30:00.000Z");
  } finally {
    if (zone === undefined) delete process.env.TZ;
    else process.env.TZ = zone;
  }
});

test("without room for a reading, none can be entered", async () => {
  let room = false;
  const { at, type, pass, page } = setup({ noRoom: () => !room });
  await settle();
  assert.match(page.textContent, /no water reading can be entered here/);
  assert.equal(at("field-value"), null);
  room = true;
  await pass(10);
  assert.ok(at("field-value"));
  // Not even one that is typed already, and it is still there afterwards.
  type("value", "80");
  room = false;
  await pass(10);
  assert.equal(at("field-value"), null);
  room = true;
  await pass(10);
  assert.equal(at("field-value")!.value, "80");
});
