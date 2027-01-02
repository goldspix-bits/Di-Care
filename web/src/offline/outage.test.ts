import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { Tablet } from "./tablet.ts";
import type { UnsavedList } from "./unsaved.ts";
import type { Device, OwnBody, Row, Shelf, TabletView } from "./types.ts";

const { createTablet } = await import("./tablet.ts");
const { mountStrip } = await import("./strip.ts");
const { mountOutage } = await import("./outage.ts");
const NOW = Date.parse("2026-12-24T12:00:00Z");
const booking = {
  session_id: "booked-1",
  source_booking_id: "B-9",
  service_date: "2026-12-24",
  shift_code: "AM",
  patient_ref: "PAT-9",
  patient_id: "p9",
};
const running = {
  session_id: "run-1",
  version: 2,
  source_booking_id: "B-1",
  service_date: "2026-12-24",
  patient_ref: "PAT-1",
  patient_id: "p1",
  station_id: "station-1",
};
const COPY = {
  taken_at: "2026-12-24T11:00:00Z",
  sessions: [],
  scanned: [running],
  kits: [],
  serials: [],
  lots: [],
  complete: true,
  booked: [booking],
  stations: ["station-1"],
  meters: [
    {
      meter_id: "meter-1",
      kind: "tds",
      unit: "ppm",
      loop_id: "l",
      maximum: "50",
      last_hold_id: "hold-1",
    },
  ],
};

/** What the time field gives for this moment: local digits, without a zone. */
const local = (moment: string): string => {
  const at = new Date(moment);
  return new Date(at.getTime() - at.getTimezoneOffset() * 60_000)
    .toISOString()
    .slice(0, 16);
};

async function open(
  own: (body: OwnBody) => Promise<unknown>,
  found: { copy: unknown; time: number } = { copy: COPY, time: NOW },
) {
  let device: Device | null = null;
  let rows: Row[] = [];
  let last = 0;
  let copy: unknown = null;
  let facts: unknown = null;
  const sent: string[] = [];
  const shelf: Shelf = {
    device: async () => device,
    begin: async (first) => (device ??= first),
    enrolled: async () => {
      device = { ...device!, enrolled: true };
    },
    add: async (row) => {
      rows.push({ ...row, sequence: ++last, status: null, reason: null });
    },
    rows: async () => rows.map((row) => ({ ...row })),
    settle: async (id, status, reason) => {
      rows = rows.map((r) =>
        r.event_id === id ? { ...r, status, reason } : r,
      );
    },
    remove: async (id) => {
      rows = rows.filter((row) => row.event_id !== id);
    },
    close: () => undefined,
  };
  const start = (scans = true) =>
    createTablet({
      shelf,
      me: "avery",
      changed: () => undefined,
      now: () => found.time,
      alone: (_name, work) => work(),
      dropCopy: async () => void (copy = null),
      copies: scans
        ? {
            copy: async () => copy as never,
            keepCopy: async (value) => {
              copy = value;
            },
            facts: async () => facts as never,
            keepFacts: async (value) => {
              facts = value;
            },
            ask: async () => "asked",
            asked: async () => "asked",
            forget: async () => void (copy = null),
            fetch: async () => found.copy as never,
          }
        : undefined,
      server: {
        sync: async (_device, events) => {
          sent.push(...events.map(({ body }) => body.kind));
          return {
            results: events.map(({ sequence, event_id }) => ({
              sequence,
              event_id,
              status: "accepted" as const,
              reason: null,
            })),
          } as never;
        },
        own: async (_key, body) => {
          sent.push(body.kind);
          return own(body);
        },
        known: async () => false,
        enrol: async () => undefined,
      },
    });
  const tablet = start();
  await tablet.setUp();
  await tablet.refresh();
  return {
    tablet,
    sent,
    rows: () => rows,
    // Somebody else unlocks it, or it was switched off.
    reopen: async (scans = true) => {
      const next = start(scans);
      await next.load();
      return next;
    },
    lose: () => (device = null),
  };
}
const sheet = {
  kind: "paper" as const,
  session_id: "booked-1",
  request: {
    paper_ref: "S-1",
    station_id: "station-1",
    started_at: "2026-12-24T06:00:00Z",
    ended_at: "2026-12-24T10:00:00Z",
    outcome: "completed" as const,
  },
};
const use = {
  kind: "use" as const,
  session_id: "booked-1",
  request: { serial: "DZ-1" } as never,
};
const reading = {
  kind: "reading" as const,
  request: {
    meter_id: "meter-1",
    value: "9",
    unit: "ppm",
    captured_at: "2026-12-24T11:30:00Z",
  },
};

test("entries leave in the order in which they were saved", async () => {
  const { tablet, sent, rows } = await open(async () => ({}));
  await tablet.save("1", reading);
  await tablet.save("2", sheet);
  assert.deepEqual(
    tablet.view().running.map((one) => one.session_id),
    ["booked-1"],
  );
  assert.deepEqual(tablet.view().booked, []);
  await tablet.save("3", use);
  assert.deepEqual(tablet.view().running, []);
  await tablet.send(true);
  assert.deepEqual(sent, ["reading", "paper", "use"]);
  assert.deepEqual(tablet.view().waiting, []);
  assert.deepEqual(tablet.view().attention, []);
  // The copy still offers the treatment, so its end is remembered.
  assert.deepEqual(
    rows().map((row) => row.status),
    ["accepted"],
  );
});

test("a refused entry stays for its author, and the next one goes out", async () => {
  const { tablet, sent } = await open(async () => {
    throw { status: 409, detail: { code: "already_begun" } };
  });
  await tablet.save("1", sheet);
  await tablet.save("2", reading);
  await tablet.send(true);
  assert.deepEqual(sent, ["paper", "reading"]);
  const [kept] = tablet.view().attention;
  assert.deepEqual([kept?.status, kept?.reason], ["refused", "already_begun"]);
});

test("without an answer everything waits, in its order", async () => {
  const { tablet, sent, rows } = await open(async () => {
    throw { status: 503 };
  });
  await tablet.save("1", sheet);
  await tablet.save("2", use);
  await tablet.send(true);
  assert.deepEqual(sent, ["paper"]);
  assert.equal(rows().length, 2);
  assert.equal(tablet.view().reached, false);
});

function screen(
  tablet: Tablet,
  actions: string[],
  now = () => NOW,
  unsaved?: UnsavedList,
) {
  const { page, root } = createPage();
  const view = mountOutage(root, {
    tablet,
    can: (action) => actions.includes(action),
    me: "avery",
    now,
    unsaved,
  });
  const at = (selector: string) =>
    page.querySelector(selector) as FakeElement | null;
  return {
    view,
    at,
    text: () => page.textContent ?? "",
    fill: (name: string, value: string) => {
      const node = at(`[data-field-${name}]`)!;
      node.value = value;
      node.dispatchEvent({ type: "input" });
      node.dispatchEvent({ type: "change" });
    },
    click: async (selector: string) => {
      at(selector)!.click();
      for (let n = 0; n < 20; n++) {
        await new Promise((resolve) => setTimeout(resolve, 5));
        await settle();
      }
      view.render();
    },
  };
}
const ALL = ["reading.record", "session.start", "session.terminate"];

test("the outage screen records work, and offers no start", async () => {
  const { tablet } = await open(async () => {
    throw { status: 503 };
  });
  const page = screen(tablet, ALL);
  assert.equal(page.at("[data-outage-paper]"), null);
  await tablet.save("0", reading);
  page.view.render();
  assert.match(page.text(), /Start no treatment here/);

  page.fill("outage-meter", "meter-1");
  page.fill("outage-value", "80");
  await page.click("[data-outage-reading]");
  assert.match(page.text(), /above the limit of 50 ppm/);

  await page.click("[data-outage-finish]");
  assert.match(page.text(), /Choose the session and enter when it ended/);
  page.fill("outage-session", "run-1");
  page.fill("outage-ended", local("2026-12-24T11:45:00Z"));
  await page.click("[data-outage-finish]");

  page.fill("paper-session", "booked-1");
  page.fill("paper-station", "station-1");
  page.fill("paper-sheet", "s-7");
  page.fill("paper-from", local("2026-12-24T06:00:00Z"));
  page.fill("paper-to", local("2026-12-24T13:00:00Z"));
  await page.click("[data-outage-paper]");
  assert.match(page.text(), /The treatment has to be over/);
  page.fill("paper-to", local("2026-12-24T10:00:00Z"));
  await page.click("[data-outage-paper]");
  assert.match(page.text(), /Treatment of B-9/);

  const waiting = tablet.view().waiting.map(({ body }) => body);
  assert.deepEqual(
    waiting.map(({ kind }) => kind),
    ["reading", "reading", "finish", "paper"],
  );
  const [, typed, end, paper] = waiting;
  // The stop that the list knew when the value was typed.
  assert.ok(typed?.kind === "reading");
  assert.deepEqual(typed.request.known_holds, ["hold-1"]);
  assert.ok(end?.kind === "finish" && end.version === 2);
  assert.ok(paper?.kind === "paper" && paper.request.paper_ref === "S-7");
  assert.deepEqual(tablet.view().open, []);
});

test("a form is locked until what it holds is saved", async () => {
  const { tablet } = await open(async () => {
    throw { status: 503 };
  });
  await tablet.save("0", reading);
  const saves: (() => void)[] = [];
  const { save } = tablet;
  tablet.save = async (...given) => {
    await new Promise<void>((resolve) => saves.push(resolve));
    return save(...given);
  };
  const page = screen(tablet, ALL);
  const locked = (name: string) =>
    (page.at(`[data-field-${name}]`) as unknown as { disabled: boolean })
      .disabled;
  const until = async (text: string) => {
    for (let n = 0; n < 200 && !page.text().includes(text); n++)
      await new Promise((resolve) => setTimeout(resolve, 5));
  };
  const enter = async (value: string) => {
    page.fill("outage-meter", "meter-1");
    page.fill("outage-value", value);
    await page.click("[data-outage-reading]");
  };
  await enter("9");
  // So nobody can enter the next reading into the one that is being saved.
  assert.ok(locked("outage-meter") && locked("outage-value"));
  assert.ok(!locked("outage-session") && !locked("paper-sheet"));
  await page.click("[data-outage-reading]");
  assert.equal(saves.length, 1);
  saves[0]!();
  await until("Reading 9 ppm of");
  assert.ok(!locked("outage-meter") && !locked("outage-value"));
  assert.equal(page.at("[data-field-outage-value]")!.value, "");
  await enter("80");
  assert.equal(saves.length, 2);
  saves[1]!();
  await until("Reading 80 ppm of");
  assert.match(page.text(), /above the limit of 50 ppm/);
  page.fill("outage-session", "run-1");
  page.fill("outage-ended", local("2026-12-24T11:45:00Z"));
  await page.click("[data-outage-finish]");
  assert.ok(locked("outage-session") && locked("outage-ended"));
  saves[2]!();
  await until("End of B-1");
  assert.equal(page.at("[data-field-outage-session]")!.value, "");
});

test("a value that could not be saved stays, with its warning", async () => {
  const { tablet } = await open(async () => {
    throw { status: 503 };
  });
  await tablet.save("0", reading);
  let time = NOW;
  const page = screen(tablet, ALL, () => time);
  tablet.save = async () => {
    throw new Error("QuotaExceededError");
  };
  page.fill("outage-meter", "meter-1");
  page.fill("outage-value", "80");
  await page.click("[data-outage-reading]");
  assert.match(page.text(), /could not save it/);
  assert.match(page.text(), /80 ppm is above the limit of 50 ppm/);
  assert.equal(page.at("[data-field-outage-value]")!.value, "80");
  // Typing it once more after that does not make it a newer reading.
  let again: string | undefined;
  const failed = tablet.save;
  tablet.save = async (key, body) => {
    if (body.kind === "reading") again = body.request.captured_at;
    return failed(key, body);
  };
  time += 60_000;
  page.fill("outage-value", "80.0");
  await page.click("[data-outage-reading]");
  assert.equal(again, new Date(NOW).toISOString());
  page.fill("outage-session", "run-1");
  page.fill("outage-ended", local("2026-12-24T11:45:00Z"));
  await page.click("[data-outage-finish]");
  assert.equal(
    page.at("[data-field-outage-ended]")!.value,
    local("2026-12-24T11:45:00Z"),
  );
});

test("another meter needs a value of its own", async () => {
  const [meter] = COPY.meters;
  const { tablet } = await open(
    async () => {
      throw { status: 503 };
    },
    {
      copy: { ...COPY, meters: [meter, { ...meter, meter_id: "meter-2" }] },
      time: NOW,
    },
  );
  await tablet.save("0", reading);
  let time = NOW;
  const page = screen(tablet, ALL, () => time);
  const sent: { meter_id: string; captured_at: string }[] = [];
  tablet.save = async (_key, body) => {
    if (body.kind === "reading") sent.push(body.request);
    throw new Error("QuotaExceededError");
  };
  page.fill("outage-meter", "meter-1");
  page.fill("outage-value", "9");
  page.fill("outage-value", "90");
  await page.click("[data-outage-reading]");
  time += 60_000;
  page.fill("outage-meter", "meter-2");
  assert.equal(page.at("[data-field-outage-value]")!.value, "");
  page.fill("outage-value", "9");
  await page.click("[data-outage-reading]");
  assert.deepEqual(
    sent.map((one) => [one.meter_id, Date.parse(one.captured_at) - NOW]),
    [
      ["meter-1", 0],
      ["meter-2", 60_000],
    ],
  );
});

test("somebody who may not treat gets no forms for it", async () => {
  const { tablet } = await open(async () => ({}));
  await tablet.save("0", reading);
  const page = screen(tablet, ["reading.record"]);
  assert.ok(page.at("[data-outage-reading]"));
  assert.equal(page.at("[data-outage-paper]"), null);
  assert.equal(page.at("[data-outage-finish]"), null);
});

test("the strip warns after a day, before three days and when storage is short", () => {
  const show = (hours: number, free: number | null): string => {
    const { page, root } = createPage();
    const view = {
      enrolled: true,
      reached: false,
      waiting: [],
      attention: [],
      others: 0,
      otherReadings: 0,
      unreadable: 0,
      refused: null,
      device_id: "device-1",
      copied: new Date(NOW - hours * 3_600_000).toISOString(),
      complete: true,
      running: [],
      free,
    } satisfies TabletView;
    mountStrip(root, {
      tablet: { view: () => view } as unknown as Tablet,
      canSetUp: false,
      me: "avery",
      now: () => NOW,
    });
    return page.textContent ?? "";
  };
  assert.doesNotMatch(show(23, null), /duty lead/);
  assert.match(
    show(25, null),
    /more than 24 hours. Call the regional duty lead/,
  );
  assert.match(
    show(61, null),
    /more than 60 hours. Write everything on numbered/,
  );
  assert.match(
    show(1, 10 * 1024 * 1024),
    /only 10 MB left. Nothing is deleted/,
  );
  assert.match(show(1, 900 * 1024 * 1024), /900 MB free/);
});

test("a treatment that ended here is over for a scan, also if somebody else ended it", async () => {
  for (const [body, id] of [
    [sheet, "booked-1"],
    [{ ...sheet, kind: "finish" as const, session_id: "run-1" }, "run-1"],
  ] as const) {
    for (const refused of [false, true]) {
      const { tablet, reopen } = await open(async () => {
        if (refused) throw { status: 409, detail: { code: "stale_version" } };
        return {};
      });
      assert.equal(tablet.endedHere(id), false);
      await tablet.save("1", body as never);
      assert.equal(tablet.endedHere(id), true);
      assert.equal(tablet.endedHere("another"), false);
      // The copy can still call it running after the server has it.
      await tablet.send(true);
      assert.equal(tablet.endedHere(id), true);
      if (!refused) continue;
      // The author has seen it, and the copy still calls it running.
      await tablet.dismiss("1");
      const next = await reopen();
      assert.equal(next.endedHere(id), true);
      assert.deepEqual([next.view().attention, next.view().waiting], [[], []]);
      // It can be entered again, if the refusal had another reason.
      const { booked, open: running } = next.view();
      assert.ok(
        [...booked!, ...running!].some(({ session_id }) => session_id === id),
      );
    }
  }
});

test("an end that the server has is remembered as long as an older list can live", async () => {
  for (const [body, id] of [
    [sheet, "booked-1"],
    [{ ...sheet, kind: "finish" as const, session_id: "run-1" }, "run-1"],
  ] as const) {
    const found = { copy: COPY as unknown, time: NOW };
    const { tablet, rows, reopen } = await open(async () => ({}), found);
    await tablet.save("1", body as never);
    await tablet.send(true);
    const next = await reopen();
    assert.equal(next.endedHere(id), true);
    assert.deepEqual([next.view().waiting, next.view().attention], [[], []]);
    // It is not offered to be ended or entered once more.
    assert.ok(!next.view().open!.some((one) => one.session_id === id));
    assert.ok(!next.view().booked!.some((one) => one.session_id === id));
    // A scan that is open, and a list that another tab still fetched, need it longer.
    found.copy = { ...COPY, booked: [], sessions: [], scanned: [] };
    await next.refresh(true);
    assert.equal(next.endedHere(id), true);
    found.copy = COPY;
    await next.refresh(true);
    assert.equal(next.endedHere(id), true);
    // One that cannot be read can belong to any of them, sent or not.
    const [whole] = rows();
    const { data, status } = whole!;
    for (const kind of [status, null]) {
      Object.assign(whole!, { data: new ArrayBuffer(4), status: kind });
      const other = await reopen();
      assert.equal(other.endedHere("another"), true);
      assert.equal(other.view().unreadable, 1);
    }
    Object.assign(whole!, { data, status });
    // The clock of the tablet was days behind. The list has the server's time.
    found.time += 96 * 3_600_000;
    found.copy = { ...COPY, taken_at: new Date(found.time).toISOString() };
    await next.refresh(true);
    // Somebody who does not scan does not see that list, and forgets nothing either.
    await reopen(false);
    const right = await reopen();
    assert.equal(right.endedHere(id), true);
    found.time += 73 * 3_600_000;
    const later = await reopen();
    assert.equal(later.endedHere(id), false);
    assert.equal(rows().length, 0);
  }
});

test("without a list for a scan, an end is forgotten once no list can hold it", async () => {
  const found = { copy: COPY as unknown, time: NOW };
  const { tablet, rows, reopen } = await open(async () => ({}), found);
  await tablet.save("1", sheet);
  // It waited long, and a list from just before it was sent still offers it.
  found.time += 100 * 3_600_000;
  await tablet.send(true);
  await reopen();
  assert.equal(rows().length, 1);
  found.time += 73 * 3_600_000;
  await reopen();
  assert.equal(rows().length, 0);
});

test("entries whose key is gone still stop a start and a release", async () => {
  const { tablet, lose, reopen, rows } = await open(async () => {
    throw { status: 503 };
  });
  await tablet.save("1", reading);
  lose();
  const next = await reopen();
  assert.equal(next.view().unreadable, 1);
  const { page, root } = createPage();
  mountStrip(root, { tablet: next, me: "avery", canSetUp: true });
  assert.match(page.textContent, /cannot be read/);
  page.querySelector("[data-forget-unreadable]")!.click();
  await settle();
  assert.equal(rows().length, 0);
  assert.equal(next.view().unreadable, 0);
});

test("an end that nobody can read takes the old list with it once it is removed", async () => {
  const { tablet, rows, reopen } = await open(async () => ({}));
  await tablet.save("1", {
    ...sheet,
    kind: "finish",
    session_id: "run-1",
  } as never);
  await tablet.send(true);
  rows()[0]!.data = new ArrayBuffer(4);
  // The manager who removes it does not scan.
  const manager = await reopen(false);
  assert.equal(manager.view().unreadable, 1);
  await manager.forgetUnreadable();
  const next = await reopen();
  assert.equal(next.view().unreadable, 0);
  assert.equal(next.view().copied, null);
  assert.deepEqual(next.view().running, []);
});

test("a value typed first goes when the chosen meter is changed", async () => {
  const [meter] = COPY.meters;
  const { tablet } = await open(
    async () => {
      throw { status: 503 };
    },
    {
      copy: { ...COPY, meters: [meter, { ...meter, meter_id: "meter-2" }] },
      time: NOW,
    },
  );
  await tablet.save("0", reading);
  let time = NOW;
  const page = screen(tablet, ALL, () => time);
  const sent: { meter_id: string; captured_at: string }[] = [];
  tablet.save = async (_key, body) => {
    if (body.kind === "reading") sent.push(body.request);
    throw new Error("QuotaExceededError");
  };
  page.fill("outage-value", "9");
  page.fill("outage-meter", "meter-1");
  assert.equal(page.at("[data-field-outage-value]")!.value, "9");
  time += 60_000;
  page.fill("outage-meter", "meter-2");
  assert.equal(page.at("[data-field-outage-value]")!.value, "");
  page.fill("outage-value", "9");
  await page.click("[data-outage-reading]");
  assert.deepEqual(
    sent.map((one) => [one.meter_id, Date.parse(one.captured_at) - NOW]),
    [["meter-2", 60_000]],
  );
});

test("a time that came twice needs a choice, and one that never came is refused", async () => {
  const zone = process.env.TZ;
  process.env.TZ = "America/New_York";
  try {
    const now = Date.parse("2026-11-02T12:00:00Z");
    const { tablet } = await open(
      async () => {
        throw { status: 503 };
      },
      { copy: { ...COPY, taken_at: "2026-11-02T11:00:00Z" }, time: now },
    );
    await tablet.save("0", reading);
    const page = screen(tablet, ALL, () => now);
    const sent: { kind: string; request: Record<string, unknown> }[] = [];
    tablet.save = async (_key, body) => {
      sent.push(body as never);
      return true;
    };
    page.fill("outage-session", "run-1");
    page.fill("outage-ended", "2026-03-08T02:30");
    await page.click("[data-outage-finish]");
    assert.equal(sent.length, 0);
    assert.match(page.text(), /did not exist/);
    page.fill("outage-ended", "2026-11-01T01:30");
    await page.click("[data-outage-finish]");
    assert.equal(sent.length, 0);
    assert.match(page.text(), /came twice/);
    page.fill("which-outage-ended", "2026-11-01T06:30:00.000Z");
    await page.click("[data-outage-finish]");
    assert.equal(sent[0]!.request.occurred_at, "2026-11-01T06:30:00.000Z");

    page.fill("paper-session", "booked-1");
    page.fill("paper-station", "station-1");
    page.fill("paper-sheet", "S-1");
    page.fill("paper-from", "2026-11-01T00:30");
    page.fill("paper-to", "2026-11-01T01:30");
    await page.click("[data-outage-paper]");
    assert.equal(sent.length, 1);
    page.fill("which-paper-to", "2026-11-01T06:30:00.000Z");
    await page.click("[data-outage-paper]");
    assert.deepEqual(
      [sent[1]!.request.started_at, sent[1]!.request.ended_at],
      ["2026-11-01T04:30:00.000Z", "2026-11-01T06:30:00.000Z"],
    );
  } finally {
    if (zone === undefined) delete process.env.TZ;
    else process.env.TZ = zone;
  }
});

test("a reading that could not be stored keeps its key, and stops starts", async () => {
  const { createUnsaved } = await import("./unsaved.ts");
  const { tablet } = await open(async () => {
    throw { status: 503 };
  });
  await tablet.save("0", reading);
  const kept = new Map<string, string>();
  const place = {
    get length() {
      return kept.size;
    },
    key: (n: number) => [...kept.keys()][n] ?? null,
    getItem: (key: string) => kept.get(key) ?? null,
    setItem: (key: string, value: string) => void kept.set(key, value),
    removeItem: (key: string) => void kept.delete(key),
  };
  let blind = false;
  const list = createUnsaved({
    name: "one",
    me: "avery",
    storage: () => {
      if (blind) throw new Error("SecurityError");
      return place;
    },
    send: async () => ({}),
    changed: () => undefined,
  });
  const keys: string[] = [];
  const values: string[] = [];
  let how: "throws" | "no" | "yes" = "throws";
  tablet.save = async (key, body) => {
    keys.push(key);
    if (body.kind === "reading") values.push(body.request.value);
    if (how === "throws") throw new Error("QuotaExceededError");
    return how === "yes";
  };
  const page = screen(tablet, ALL, undefined, list);
  page.fill("outage-meter", "meter-1");
  page.fill("outage-value", "80");
  blind = true;
  // Without room for it, nothing takes the reading, and it says so.
  await page.click("[data-outage-reading]");
  assert.equal(keys.length, 0);
  assert.equal(list.list()[0]?.refused, "no_room");
  assert.match(page.text(), /no room to keep this reading/);
  blind = false;
  page.view.render();
  await page.click("[data-outage-reading]");
  assert.equal(list.list().length, 1);
  // Another spelling is still the same measurement. A manager stopped the tablet.
  how = "no";
  page.fill("outage-value", "80.0");
  await page.click("[data-outage-reading]");
  assert.equal(list.list().length, 1);
  how = "yes";
  await page.click("[data-outage-reading]");
  assert.equal(list.list().length, 0);
  assert.equal(keys.length, 3);
  assert.equal(new Set(keys).size, 1);
  assert.deepEqual(values, ["80", "80", "80"]);
  // Two that could not be saved, and then the first one again.
  how = "no";
  for (const value of ["70", "71", "70"]) {
    page.fill("outage-value", value);
    await page.click("[data-outage-reading]");
  }
  const [first, second, again] = keys.slice(3);
  assert.notEqual(first, second);
  assert.equal(again, first);
  how = "yes";
  await page.click("[data-outage-reading]");
  const before = new Set(keys).size;
  // The next one is another reading.
  page.fill("outage-value", "80");
  await page.click("[data-outage-reading]");
  assert.equal(new Set(keys).size, before + 1);
});

test("a reading that the server did not count is not said to be saved again", async () => {
  const { tablet } = await open(async () => {
    throw { status: 503 };
  });
  await tablet.save("0", reading);
  const page = screen(tablet, ALL);
  let asked = 0;
  tablet.save = async () => {
    asked++;
    throw { status: 409, detail: { code: "entry_refused" } };
  };
  page.fill("outage-meter", "meter-1");
  page.fill("outage-value", "80");
  await page.click("[data-outage-reading]");
  assert.match(page.text(), /did not count/);
  // Only a new value of the meter goes out.
  await page.click("[data-outage-reading]");
  assert.equal(asked, 1);
  assert.doesNotMatch(page.text(), /was saved on this tablet/);
});

test("without room for a reading, none can be entered", async () => {
  const { createUnsaved } = await import("./unsaved.ts");
  const { tablet } = await open(async () => {
    throw { status: 503 };
  });
  await tablet.save("0", reading);
  const list = createUnsaved({
    name: "one",
    me: "avery",
    storage: () => {
      throw new Error("SecurityError");
    },
    send: async () => ({}),
    changed: () => undefined,
  });
  const page = screen(tablet, ALL, undefined, list);
  assert.match(page.text(), /no water reading can be entered here/);
  assert.throws(() => page.fill("outage-value", "80"));
});

test("a reading settled in the meantime is not shown as a storage failure", async () => {
  const { createUnsaved } = await import("./unsaved.ts");
  const { tablet } = await open(async () => {
    throw { status: 503 };
  });
  await tablet.save("0", reading);
  const kept = new Map<string, string>();
  const place = {
    get length() {
      return kept.size;
    },
    key: (n: number) => [...kept.keys()][n] ?? null,
    getItem: (key: string) => kept.get(key) ?? null,
    setItem: (key: string, value: string) => void kept.set(key, value),
    removeItem: (key: string) => void kept.delete(key),
  };
  const list = createUnsaved({
    name: "one",
    me: "avery",
    storage: () => place,
    send: async () => ({}),
    changed: () => undefined,
  });
  const keys: string[] = [];
  let mode: "settled" | "save" = "settled";
  tablet.save = async (key) => {
    keys.push(key);
    if (mode === "settled")
      throw { status: 409, detail: { code: "settled_meanwhile" } };
    return true;
  };
  const page = screen(tablet, ALL, undefined, list);
  page.fill("outage-meter", "meter-1");
  page.fill("outage-value", "80");
  await page.click("[data-outage-reading]");
  assert.match(page.text(), /settled this reading in the meantime/);
  assert.doesNotMatch(page.text(), /could not save it/);
  // Because it was not kept in `failed`, saving the same reading again gets a new key.
  mode = "save";
  await page.click("[data-outage-reading]");
  assert.equal(keys.length, 2);
  assert.notEqual(keys[0], keys[1]);
});
