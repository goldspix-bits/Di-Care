import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { RosterOperations, SessionView } from "./types.ts";

const { mountRoster, localDate } = await import("./roster.ts");

function session(id: string, date: string): SessionView {
  return {
    session_id: id,
    booking_id: `booking-${id}`,
    source_booking_id: `SOURCE-${id}`,
    patient_ref: `patient-${id}`,
    service_date: date,
    shift_code: "AM",
    booked_service: "dialysis",
    payer_code: "self",
    state: "draft",
    version: 1,
    reason: null,
    disposition: null,
  } as unknown as SessionView;
}

const station = {
  station_id: "station-1",
  loop_id: "loop-1",
  loop_version: 3,
  readiness: "released",
};

function preview(date: string, checksum: string) {
  return {
    preview: {
      source: "register",
      checksum,
      expected: 1,
      accepted: [{ service_date: date }],
      duplicates: [],
      rejected: [],
    },
    last_good_import: null,
  };
}

function setup(changes: Partial<Record<keyof RosterOperations, unknown>> = {}) {
  const days: Record<string, SessionView[]> = {
    "2026-12-01": [session("A", "2026-12-01"), session("C", "2026-12-01")],
    "2026-12-02": [session("B", "2026-12-02")],
  };
  let keys = 0;
  const operations = {
    initialServiceDate: "2026-12-01",
    createIdempotencyKey: () => `key-${++keys}`,
    now: () => "2026-12-01T08:00:00Z",
    readStations: async () => ({ stations: [station] }),
    readRoster: async ({ service_date }: { service_date: string }) => ({
      counts: {},
      sessions: days[service_date] ?? [],
      next_cursor: null,
    }),
    ...changes,
  } as unknown as RosterOperations;
  const { root, page } = createPage();
  const dispose = mountRoster(root, operations);
  const find = (selector: string): FakeElement => {
    const node = page.querySelector(`[${selector}]`);
    assert.ok(node, `${selector} is missing`);
    return node;
  };
  const change = (selector: string, value: string): void => {
    const node = find(selector);
    node.value = value;
    node.dispatchEvent({ type: "change" });
  };
  const chooseFile = async (name: string): Promise<void> => {
    const input = find("data-roster-file") as FakeElement & { files: unknown };
    input.files = [{ name, text: async () => name }];
    input.dispatchEvent({ type: "change" });
    await settle();
  };
  return { page, find, change, chooseFile, dispose };
}

test("a patient confirmation never carries over to another patient", async () => {
  const { find, change, page } = setup();
  await settle();
  find("data-roster-confirm").click();
  assert.equal(find("data-roster-start").disabled, false);

  change("data-roster-date", "2026-12-02");
  await settle();

  assert.match(page.textContent, /patient-B/);
  assert.equal(find("data-roster-confirm").checked, false);
  assert.equal(find("data-roster-start").disabled, true);
});

test("a failed start for one patient is not retried for the next one", async () => {
  const keys: string[] = [];
  const { find, change } = setup({
    start: async ({ key }: { key: string }) => {
      keys.push(key);
      throw new Error("Connection lost");
    },
  });
  await settle();
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  await settle();
  change("data-roster-date", "2026-12-02");
  await settle();
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  await settle();
  assert.deepEqual(keys, ["key-1", "key-2"]);
});

test("the selection stays put until a running start has finished", async () => {
  let finish: (value: unknown) => void = () => {};
  const { find, page } = setup({
    start: () => new Promise((resolve) => (finish = resolve)),
  });
  await settle();
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  find('data-session-id="C"').click();
  assert.equal(find("data-roster-date").disabled, true);
  assert.equal(
    find('data-session-id="A"').getAttribute("aria-selected"),
    "true",
  );

  finish({
    session: { ...session("A", "2026-12-01"), state: "started", version: 2 },
    receipt: { event_id: "event-1" },
  });
  await settle();
  assert.match(page.textContent, /Started SOURCE-A/);
  find('data-session-id="C"').click();
  find("data-roster-confirm").click();
  assert.equal(find("data-roster-start").disabled, false);
});

test("a commit uses the date and key of the file it saves", async () => {
  const sent: Array<{ key: string; source_date: string; body: string }> = [];
  const { change, chooseFile, find } = setup({
    preview: async ({ content }: { content: string }) =>
      preview(content === "first" ? "2026-12-01" : "2026-12-02", content),
    commit: async (input: (typeof sent)[number]) => {
      sent.push(input);
      throw { status: 422, detail: { code: "refused", retry: "never" } };
    },
  });
  await settle();
  await chooseFile("first");
  find("data-roster-commit").click();
  await settle();
  await chooseFile("second");
  change("data-roster-date", "2026-12-01");
  await settle();
  find("data-roster-commit").click();
  await settle();
  assert.deepEqual(
    sent.map(({ key, source_date, body }) => [key, source_date, body]),
    [
      ["key-1", "2026-12-01", "first"],
      ["key-2", "2026-12-02", "second"],
    ],
  );
});

test("the roster opens on the date at the centre, not the UTC date", () => {
  const early = new Date(2026, 11, 24, 0, 30);
  assert.equal(localDate(early), "2026-12-24");
});

test("a started session opens its own scan and returns to it", async () => {
  const opened: string[] = [];
  const started = { ...session("C", "2026-12-01"), state: "started" };
  const { find, page } = setup({
    initialSessionId: "C",
    readRoster: async () => ({
      counts: {},
      sessions: [session("A", "2026-12-01"), started],
      next_cursor: null,
    }),
    openScan: ({ session_id }: { session_id: string }) =>
      opened.push(session_id),
  });
  await settle();
  find("data-roster-open-scan").click();
  assert.deepEqual(opened, ["C"]);
  find('data-session-id="A"').click();
  assert.equal(page.querySelector("[data-roster-open-scan]"), null);
});

const opening = {
  readSerial: async () => ({
    serial: "DZ-3",
    lot_code: "L-DZ",
    item_code: "DZ",
    owner: "OPERATOR",
  }),
  findLots: async ({ code }: { code: string }) => ({
    lots:
      code === "L-DZ"
        ? [
            {
              lot_id: "lot-x",
              lot_code: code,
              item_id: "item-x",
              item_code: "X",
            },
            {
              lot_id: "lot-dz",
              lot_code: code,
              item_id: "item-dz",
              item_code: "DZ",
            },
          ]
        : [
            {
              lot_id: "lot-t",
              lot_code: code,
              item_id: "item-t",
              item_code: "T",
            },
          ],
  }),
};

test("supplies opened before a cancellation are recorded with it", async () => {
  const sent: Array<{ body: { opened?: unknown } }> = [];
  const { find, change } = setup({
    ...opening,
    closeUndelivered: async (input: (typeof sent)[number]) => {
      sent.push(input);
      throw new Error("Connection lost");
    },
  });
  await settle();
  const add = async (kind: string, code: string, qty: string) => {
    change("data-roster-opened-kind", kind);
    for (const [field, value] of [
      ["data-roster-opened-code", code],
      ["data-roster-opened-qty", qty],
    ]) {
      const node = page(field);
      if (!node) continue;
      node.value = value;
      node.dispatchEvent({ type: "input" });
    }
    find("data-roster-opened-add").click();
    await settle();
  };
  const page = (selector: string) =>
    find("data-roster-undelivered-section").querySelector(`[${selector}]`);
  await add("serial", "DZ-3", "");
  await add("lot", "L-T", "2");
  const reason = find("data-roster-undelivered-reason");
  reason.value = "Patient declined";
  reason.dispatchEvent({ type: "input" });
  find("data-roster-undelivered-submit").click();
  await settle();
  find("data-roster-undelivered-submit").click();
  await settle();

  assert.deepEqual(sent[0].body.opened, [
    {
      line_id: "key-1",
      item_id: "item-dz",
      lot_id: "lot-dz",
      quantity: "1",
      serial: "DZ-3",
    },
    { line_id: "key-2", item_id: "item-t", lot_id: "lot-t", quantity: "2" },
  ]);
  assert.deepEqual(sent[1], sent[0]);
});

test("opened supplies stay with the session they were added to", async () => {
  const { find, page } = setup(opening);
  await settle();
  find("data-roster-opened-code").value = "DZ-3";
  find("data-roster-opened-code").dispatchEvent({ type: "input" });
  find("data-roster-opened-add").click();
  await settle();
  assert.match(page.textContent, /DZ-3/);
  find('data-session-id="C"').click();
  assert.doesNotMatch(page.textContent, /DZ-3/);
});

test("the keyboard focus survives a redraw and a running command", async () => {
  let finish: (value: unknown) => void = () => {};
  const running = { ...session("B", "2026-12-01"), state: "started" };
  const { page, find } = setup({
    readRoster: async () => ({
      counts: {},
      sessions: [session("C", "2026-12-01"), running],
      next_cursor: null,
    }),
    finish: () => new Promise((resolve) => (finish = resolve)),
  });
  await settle();
  const focused = () => page.ownerDocument.activeElement;
  const press = (selector: string): void => {
    find(selector).focus();
    find(selector).click();
  };
  press('data-session-id="C"');
  assert.ok(focused() === find('data-session-id="C"'));
  press("data-roster-confirm");
  assert.ok(focused() === find("data-roster-confirm"));
  press('data-session-id="B"');
  press("data-roster-end-session");
  finish({
    session: { ...running, version: 2 },
    receipt: { event_id: "event-1" },
  });
  await settle();
  assert.ok(focused() === find("data-roster-end-session"));
});

test("another day's patients never stay listed under a new date", async () => {
  const { find, change, page } = setup({
    readRoster: async ({ service_date }: { service_date: string }) => {
      if (service_date !== "2026-12-01") throw new Error("Connection lost");
      return {
        counts: { draft: 1 },
        sessions: [session("A", "2026-12-01")],
        next_cursor: null,
      };
    },
  });
  await settle();
  find("data-roster-confirm").click();

  change("data-roster-date", "2026-12-02");
  await settle();
  assert.match(page.textContent, /Connection lost/);
  assert.doesNotMatch(page.textContent, /patient-A/);
  assert.equal(page.querySelector("[data-roster-start]"), null);
  assert.equal(page.querySelector("[data-count-draft]"), null);
});

test("a command waits for a running refresh", async () => {
  let reply: (value: unknown) => void = () => {};
  let reads = 0;
  let starts = 0;
  const answer = {
    counts: {},
    sessions: [session("A", "2026-12-01")],
    next_cursor: null,
  };
  const { find } = setup({
    readRoster: async () =>
      ++reads === 1 ? answer : new Promise((resolve) => (reply = resolve)),
    start: async () => {
      starts += 1;
      throw new Error("Connection lost");
    },
  });
  await settle();
  find("data-roster-confirm").click();
  find("data-roster-refresh").click();
  await settle();
  for (const button of ["start", "undelivered-submit"])
    assert.equal(find(`data-roster-${button}`).disabled, true, button);
  find("data-roster-start").click();

  reply(answer);
  await settle();
  assert.equal(starts, 0);
  assert.equal(find("data-roster-start").disabled, false);
});

test("a saved file for another day clears the old day's patients", async () => {
  const { find, chooseFile, page } = setup({
    preview: async () => preview("2026-12-02", "sum"),
    commit: async () => ({
      batch: { id: "batch-1" },
      bookings: 1,
      receipt: { event_id: "event-1" },
    }),
    readRoster: async ({ service_date }: { service_date: string }) => {
      if (service_date !== "2026-12-01") throw new Error("Connection lost");
      return {
        counts: {},
        sessions: [session("A", "2026-12-01")],
        next_cursor: null,
      };
    },
  });
  await settle();
  await chooseFile("next.csv");
  find("data-roster-commit").click();
  await settle();
  assert.equal(find("data-roster-date").value, "2026-12-02");
  assert.doesNotMatch(page.textContent, /patient-A/);
});

test("a dialyzer is checked before the start, for one patient only", async () => {
  const asked: unknown[] = [];
  const { find, page, change } = setup({
    checkDialyzer: async (input: { serial: string }) => {
      asked.push(input);
      return {
        serial: {
          serial: input.serial,
          uses: 0,
          max_uses: 1,
          owner: "OPERATOR",
        },
        problem: input.serial === "BAD" ? "wrong_patient" : null,
        day: "2026-12-01",
      };
    },
  });
  await settle();
  const check = async (serial: string) => {
    find("data-roster-dialyzer").value = serial;
    find("data-roster-dialyzer-check").click();
    await settle();
  };
  await check(" BAD ");
  assert.deepEqual(asked, [{ session_id: "A", serial: "BAD" }]);
  find('data-roster-dialyzer-answer="stop"');
  assert.match(page.textContent, /belongs to another patient/);
  await check("GOOD");
  find('data-roster-dialyzer-answer="ok"');
  // It is advice. Whoever confirmed the patient can still start.
  find("data-roster-confirm").click();
  assert.equal(find("data-roster-start").disabled, false);
  change("data-roster-date", "2026-12-02");
  await settle();
  assert.equal(page.querySelector("[data-roster-dialyzer-answer]"), null);
});

const lost = () => {
  throw new Error("Connection lost");
};

test("a late receipt never clears another patient's command", async () => {
  let answer: (value: unknown) => void = () => {};
  const keys: string[] = [];
  const { find, page } = setup({
    start: async ({ key }: { key: string }) => {
      keys.push(key);
      return lost();
    },
    readReceipt: () => new Promise((resolve) => (answer = resolve)),
  });
  await settle();
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  await settle();
  find("data-roster-check-receipt").click();
  find('data-session-id="C"').click();
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  await settle();
  answer({ event_id: "event-A" });
  await settle();
  assert.doesNotMatch(page.textContent, /already saved/);
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  await settle();
  assert.deepEqual(keys, ["key-1", "key-2", "key-2"]);
});

test("a file and a patient's command never run at the same time", async () => {
  let finish: (value: unknown) => void = () => {};
  let commits = 0;
  const { find, page, chooseFile } = setup({
    preview: async () => preview("2026-12-01", "sum"),
    start: () => new Promise((resolve) => (finish = resolve)),
    commit: async () => {
      commits += 1;
      return lost();
    },
  });
  await settle();
  await chooseFile("day.csv");
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  assert.equal(find("data-roster-commit").disabled, true);
  find("data-roster-commit").click();
  assert.equal(commits, 0);
  finish({
    session: { ...session("A", "2026-12-01"), state: "started", version: 2 },
    receipt: { event_id: "event-1" },
  });
  await settle();
  assert.match(page.textContent, /Started SOURCE-A/);
  assert.equal(find("data-roster-commit").disabled, false);
});

test("a file whose answer was lost keeps its key beside a patient's command", async () => {
  const sent: string[] = [];
  const failing = async ({ key }: { key: string }) => {
    sent.push(key);
    return lost();
  };
  const { find, chooseFile } = setup({
    preview: async () => preview("2026-12-01", "sum"),
    start: failing,
    commit: failing,
  });
  await settle();
  await chooseFile("day.csv");
  find("data-roster-commit").click();
  await settle();
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  await settle();
  find("data-roster-commit").click();
  await settle();
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  await settle();
  assert.deepEqual(sent, ["key-1", "key-2", "key-1", "key-2"]);
});

test("a refused loop is no longer shown as ready for anybody", async () => {
  const { find } = setup({
    readStations: async () => ({
      stations: [station, { ...station, station_id: "station-2" }],
    }),
    start: async () => {
      throw { status: 409, detail: { code: "release_held", retry: "never" } };
    },
  });
  await settle();
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  await settle();
  find('data-session-id="C"').click();
  find("data-roster-confirm").click();
  find('data-loop-readiness="held"');
  assert.equal(find("data-roster-start").disabled, true);
  const other = find("data-roster-station-select");
  other.value = "station-2";
  other.dispatchEvent({ type: "change" });
  find('data-loop-readiness="held"');
});

test("an opened supply keeps the quantity it was added with", async () => {
  let answer: (value: unknown) => void = () => {};
  const { find, page, change } = setup({
    findLots: () => new Promise((resolve) => (answer = resolve)),
  });
  await settle();
  change("data-roster-opened-kind", "lot");
  const type = (selector: string, value: string) => {
    find(selector).value = value;
    find(selector).dispatchEvent({ type: "input" });
  };
  type("data-roster-opened-code", "L-A");
  type("data-roster-opened-qty", "1");
  find("data-roster-opened-add").click();
  for (const part of ["kind", "qty"])
    assert.equal(find(`data-roster-opened-${part}`).disabled, true, part);
  type("data-roster-opened-qty", "4");
  answer({
    lots: [
      { lot_id: "lot-a", lot_code: "L-A", item_id: "item-a", item_code: "A" },
    ],
  });
  await settle();
  assert.match(page.textContent, /lot L-A · qty 1/);
});

test("a refused time is not sent again", async () => {
  const times: string[] = [];
  let clock = 0;
  const { find } = setup({
    now: () => `2026-12-01T08:00:0${++clock}Z`,
    readRoster: async () => ({
      counts: {},
      sessions: [{ ...session("A", "2026-12-01"), state: "started" }],
      next_cursor: null,
    }),
    finish: async ({ body }: { body: { occurred_at: string } }) => {
      times.push(body.occurred_at);
      throw {
        status: 422,
        detail: { code: "before_recorded_use", retry: "never" },
      };
    },
  });
  await settle();
  find("data-roster-end-session").click();
  await settle();
  find("data-roster-end-session").click();
  await settle();
  assert.equal(times.length, 2);
  assert.notEqual(times[0], times[1]);
});

test("the totals follow a session that changed", async () => {
  const { find } = setup({
    readRoster: async () => ({
      counts: { draft: 2, started: 0 },
      sessions: [session("A", "2026-12-01"), session("C", "2026-12-01")],
      next_cursor: null,
    }),
    start: async () => ({
      session: { ...session("A", "2026-12-01"), state: "started", version: 2 },
      receipt: { event_id: "event-1" },
    }),
  });
  await settle();
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  await settle();
  find('data-count-draft="1"');
  find('data-count-started="1"');
});

test("the first day shown is the one the centre has now", async () => {
  const asked: string[] = [];
  const { find } = setup({
    initialServiceDate: undefined,
    readStations: async () => ({
      stations: [station],
      service_date: "2026-12-02",
    }),
    readRoster: async ({ service_date }: { service_date: string }) => {
      asked.push(service_date);
      return {
        counts: {},
        sessions: [session("B", "2026-12-02")],
        next_cursor: null,
      };
    },
  });
  await settle();
  assert.equal(find("data-roster-date").value, "2026-12-02");
  find("data-roster-refresh").click();
  await settle();
  assert.deepEqual(asked, ["2026-12-02", "2026-12-02"]);
});

test("a session can be finished when the stations cannot be read", async () => {
  let reads = 0;
  const { find, page } = setup({
    readStations: async () =>
      ++reads === 1 ? { stations: [station] } : lost(),
    readRoster: async () => ({
      counts: {},
      sessions: [
        { ...session("A", "2026-12-01"), state: "started" },
        session("C", "2026-12-01"),
      ],
      next_cursor: null,
    }),
  });
  await settle();
  find("data-roster-refresh").click();
  await settle();
  assert.equal(find("data-roster-end-session").disabled, false);
  find('data-session-id="C"').click();
  find("data-roster-confirm").click();
  assert.match(page.textContent, /Nobody can start/);
  // What was known before the failure is not known now.
  find('data-loop-readiness="unknown"');
  assert.equal(find("data-roster-start").disabled, true);
  assert.equal(find("data-roster-undelivered-submit").disabled, false);
});

test("a list from before a start never brings the draft back", async () => {
  let receipt: (value: unknown) => void = () => {};
  let started: (value: unknown) => void = () => {};
  let list: (value: unknown) => void = () => {};
  let reads = 0;
  const page = (one: SessionView) => ({
    counts: {},
    sessions: [one],
    next_cursor: null,
  });
  const draft = session("A", "2026-12-01");
  const running = { ...draft, state: "started", version: 2 } as SessionView;
  const { find, chooseFile } = setup({
    preview: async () => preview("2026-12-01", "sum"),
    commit: () => Promise.reject(new Error("Connection lost")),
    readReceipt: () => new Promise((resolve) => (receipt = resolve)),
    start: () => new Promise((resolve) => (started = resolve)),
    readRoster: () =>
      ++reads === 1
        ? Promise.resolve(page(draft))
        : reads === 2
          ? new Promise((resolve) => (list = resolve))
          : Promise.resolve(page(running)),
  });
  await settle();
  await chooseFile("day.csv");
  find("data-roster-commit").click();
  await settle();
  find("data-roster-check-commit").click();
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  receipt({ event_id: "file" });
  await settle();
  started({ session: running, receipt: { event_id: "start" } });
  await settle();
  list(page(draft));
  await settle();
  find("data-roster-end-session");
});

test("an earlier look at the stations never lifts a later refusal", async () => {
  let stations: (value: unknown) => void = () => {};
  let looks = 0;
  let tries = 0;
  const held = { ...station, readiness: "held" };
  const { find, page } = setup({
    readStations: () =>
      ++looks === 1
        ? Promise.resolve({ stations: [station] })
        : looks === 2
          ? new Promise((resolve) => (stations = resolve))
          : Promise.resolve({ stations: [held] }),
    start: async () => {
      if (++tries === 1) throw new Error("Connection lost");
      throw { status: 409, detail: { code: "release_held", retry: "never" } };
    },
  });
  await settle();
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  await settle();
  find("data-roster-refresh").click();
  await settle();
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  await settle();
  stations({ stations: [station] });
  await settle();
  find('data-loop-readiness="held"');
  assert.equal(page.querySelector('[data-loop-readiness="released"]'), null);
});

test("the quantity of an opened supply never goes on to the next patient", async () => {
  const { find, change } = setup();
  await settle();
  change("data-roster-opened-kind", "lot");
  find("data-roster-opened-qty").value = "6";
  find("data-roster-opened-qty").dispatchEvent({ type: "input" });
  find('data-session-id="C"').click();
  change("data-roster-opened-kind", "lot");
  assert.equal(find("data-roster-opened-qty").value, "1");
});

test("a saved start is not offered again before the list was read", async () => {
  let reads = 0;
  const page = (one: SessionView) => ({
    counts: {},
    sessions: [one],
    next_cursor: null,
  });
  const draft = session("A", "2026-12-01");
  const { find } = setup({
    start: () => Promise.reject(new Error("Connection lost")),
    readReceipt: async () => ({ event_id: "event-1" }),
    readRoster: async () => {
      if (++reads === 2) throw new Error("Connection lost");
      return page(
        reads === 1
          ? draft
          : ({ ...draft, state: "started", version: 2 } as SessionView),
      );
    },
  });
  await settle();
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  await settle();
  find("data-roster-check-receipt").click();
  await settle();
  for (const button of ["start", "undelivered-submit"])
    assert.equal(find(`data-roster-${button}`).disabled, true, button);
  find("data-roster-refresh").click();
  await settle();
  find("data-roster-end-session");
});

test("the day of the centre is not lost while somebody looks up a lot", async () => {
  let stations: (value: unknown) => void = () => {};
  let looks = 0;
  let lots: (value: unknown) => void = () => {};
  const { find, change } = setup({
    initialServiceDate: undefined,
    patience: 1,
    readStations: () =>
      ++looks === 1
        ? new Promise((resolve) => (stations = resolve))
        : Promise.resolve({ stations: [station], service_date: "2026-12-02" }),
    readRoster: async ({ service_date }: { service_date: string }) => ({
      counts: {},
      sessions: [
        session(service_date === "2026-12-02" ? "B" : "A", service_date),
      ],
      next_cursor: null,
    }),
    findLots: () => new Promise((resolve) => (lots = resolve)),
  });
  await new Promise((resolve) => setTimeout(resolve, 20));
  await settle();
  find('data-session-id="A"');
  change("data-roster-opened-kind", "lot");
  find("data-roster-opened-code").value = "L-A";
  find("data-roster-opened-code").dispatchEvent({ type: "input" });
  find("data-roster-opened-add").click();
  stations({ stations: [station], service_date: "2026-12-02" });
  await settle();
  lots({ lots: [] });
  await settle();
  assert.equal(find("data-roster-date").value, "2026-12-02");
  find('data-session-id="B"');
});

test("a refused start needs a new look at the patient for another station", async () => {
  let tries = 0;
  const { find, change } = setup({
    readStations: async () => ({
      stations: [station, { ...station, station_id: "station-2" }],
    }),
    start: async () => {
      if (++tries === 1) throw new Error("Connection lost");
      throw {
        status: 409,
        detail: { code: "station_out_of_service", retry: "never" },
      };
    },
  });
  await settle();
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  await settle();
  find('data-session-id="C"').click();
  change("data-roster-station-select", "station-2");
  find('data-session-id="A"').click();
  // Also the repeat needs a new look, at the station it was sent for.
  assert.equal(find("data-roster-start").disabled, true);
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  await settle();
  assert.equal(tries, 2);
  assert.equal(find("data-roster-start").disabled, true);
  find("data-roster-confirm").click();
  assert.equal(find("data-roster-start").disabled, false);
});

test("another station needs a new look at who sits there", async () => {
  const { find, change } = setup({
    readStations: async () => ({
      stations: [station, { ...station, station_id: "station-2" }],
    }),
  });
  await settle();
  find("data-roster-confirm").click();
  assert.equal(find("data-roster-start").disabled, false);
  change("data-roster-station-select", "station-2");
  assert.equal(find("data-roster-confirm").checked, false);
  assert.equal(find("data-roster-start").disabled, true);
});

test("an open card notices when the water is no longer released", async () => {
  let tick: () => void = () => {};
  let stopped = false;
  let answer: () => Promise<unknown> = async () => ({ stations: [station] });
  const { find, dispose } = setup({
    readStations: () => answer(),
    every: (_: number, action: () => void) => {
      tick = action;
      return () => (stopped = true);
    },
  });
  await settle();
  find("data-roster-confirm").click();
  // Nothing changed, so nothing moves under the hand of whoever works here.
  const button = find("data-roster-start");
  tick();
  await settle();
  assert.equal(find("data-roster-start"), button);
  assert.equal(button.disabled, false);

  answer = async () => ({ stations: [{ ...station, readiness: "held" }] });
  tick();
  await settle();
  assert.equal(find("data-roster-start").disabled, true);
  answer = async () => ({ stations: [station] });
  tick();
  await settle();
  assert.equal(find("data-roster-start").disabled, false);
  answer = () => Promise.reject(new Error("Connection lost"));
  tick();
  await settle();
  assert.equal(find("data-roster-start").disabled, true);
  dispose();
  assert.equal(stopped, true);
});

test("a quiet look from before a refusal does not release the water again", async () => {
  let tick: () => void = () => {};
  let looks = 0;
  const asked: ((value: unknown) => void)[] = [];
  const { find } = setup({
    readStations: () =>
      ++looks === 1
        ? Promise.resolve({ stations: [station] })
        : new Promise((resolve) => asked.push(resolve)),
    every: (_: number, action: () => void) => {
      tick = action;
      return () => {};
    },
    start: async () => {
      throw { status: 409, detail: { code: "release_held", retry: "never" } };
    },
  });
  await settle();
  find("data-roster-confirm").click();
  tick();
  find("data-roster-start").click();
  await settle();
  // The first of the two was asked before the refusal.
  assert.equal(asked.length, 2);
  asked[0]!({ stations: [station] });
  await settle();
  // Whatever draws the card again, the refusal stays.
  find("data-roster-confirm").click();
  find("data-roster-confirm").click();
  assert.equal(find("data-roster-start").disabled, true);
});

test("a confirmation belongs to the station where it was given", async () => {
  let tries = 0;
  const { find, change } = setup({
    readStations: async () => ({
      stations: [station, { ...station, station_id: "station-2" }],
    }),
    closeUndelivered: async () => {
      if (++tries === 1) throw new Error("Connection lost");
      throw { status: 422, detail: { code: "unknown_lot", retry: "never" } };
    },
  });
  await settle();
  find("data-roster-confirm").click();
  find("data-roster-undelivered-reason").value = "patient away";
  find("data-roster-undelivered-reason").dispatchEvent({ type: "input" });
  find("data-roster-undelivered-submit").click();
  await settle();
  find('data-session-id="C"').click();
  change("data-roster-station-select", "station-2");
  find('data-session-id="A"').click();
  find("data-roster-undelivered-submit").click();
  await settle();
  assert.equal(tries, 2);
  assert.equal(find("data-roster-confirm").checked, false);
  assert.equal(find("data-roster-start").disabled, true);
});

test("nobody confirms a patient before a station is known", async () => {
  let answer: (value: unknown) => void = () => {};
  const { find } = setup({
    readStations: () => new Promise((resolve) => (answer = resolve)),
  });
  await settle();
  assert.equal(find("data-roster-confirm").disabled, true);
  find("data-roster-confirm").checked = true;
  find("data-roster-confirm").dispatchEvent({ type: "change" });
  answer({ stations: [station] });
  await settle();
  assert.equal(find("data-roster-confirm").checked, false);
  assert.equal(find("data-roster-start").disabled, true);
});

test("a water reading that waits on this tablet stops a start", async () => {
  let waits = true;
  let changed: () => void = () => {};
  let readiness = "released";
  const { find } = setup({
    readStations: async () => ({ stations: [{ ...station, readiness }] }),
    readingsWait: () => waits,
    watchHere: (act: () => void) => {
      changed = act;
      return () => {};
    },
  });
  await settle();
  find("data-roster-confirm").click();
  assert.equal(find("data-roster-start").disabled, true);
  assert.equal(
    find("data-loop-readiness").getAttribute("data-station-ready"),
    "false",
  );
  assert.match(
    find("data-loop-readiness").textContent,
    /may wait on this tablet/,
  );
  // It arrived, and put the water on hold. What was known before that is worth nothing.
  readiness = "held";
  waits = false;
  changed();
  assert.equal(find("data-roster-start").disabled, true);
  assert.equal(
    find("data-loop-readiness").getAttribute("data-loop-readiness"),
    "unknown",
  );
  await settle();
  assert.equal(
    find("data-loop-readiness").getAttribute("data-loop-readiness"),
    "held",
  );
});

test("an answer about the water that is old when it arrives releases nothing", async () => {
  const real = Date.now;
  try {
    let answer: (value: unknown) => void = () => {};
    const { find } = setup({
      readStations: () => new Promise((resolve) => (answer = resolve)),
    });
    await settle();
    // The tablet slept in between.
    Date.now = () => real() + 10 * 60_000;
    answer({ stations: [station] });
    await settle();
    assert.equal(
      find("data-loop-readiness").getAttribute("data-loop-readiness"),
      "unknown",
    );
  } finally {
    Date.now = real;
  }
});

test("a look that a command overtook is asked again at once", async () => {
  let tick: () => void = () => {};
  const answers: ((value: unknown) => void)[] = [];
  const running = { ...session("A", "2026-12-01"), state: "started" };
  const { find } = setup({
    readStations: () =>
      answers.length === 0 && answers.push(() => {})
        ? Promise.resolve({ stations: [station] })
        : new Promise((resolve) => answers.push(resolve)),
    readRoster: async () => ({
      counts: {},
      sessions: [running, session("C", "2026-12-01")],
      next_cursor: null,
    }),
    every: (_: number, action: () => void) => {
      tick = action;
      return () => {};
    },
    finish: async () => ({
      session: { ...running, state: "completed", version: 2 },
      receipt: { event_id: "event-1" },
    }),
  });
  await settle();
  tick();
  assert.equal(answers.length, 2);
  find("data-roster-end-session").click();
  await settle();
  // The answer to the first question no longer counts, so there is a second one.
  answers[1]!({ stations: [{ ...station, readiness: "held" }] });
  await settle();
  assert.equal(answers.length, 3);
  answers[2]!({ stations: [{ ...station, readiness: "held" }] });
  await settle();
  find('data-session-id="C"').click();
  find("data-roster-confirm").click();
  assert.equal(find("data-roster-start").disabled, true);
});

test("a release that is too old starts nobody after the tablet slept", async () => {
  const real = Date.now;
  try {
    let started = 0;
    let looks = 0;
    const { find } = setup({
      readStations: () =>
        ++looks === 1
          ? Promise.resolve({ stations: [station] })
          : new Promise(() => {}),
      start: async () => {
        started += 1;
        throw new Error("Connection lost");
      },
    });
    await settle();
    find("data-roster-confirm").click();
    const button = find("data-roster-start");
    assert.equal(button.disabled, false);
    Date.now = () => real() + 61_000;
    // Pressed before anything drew the screen again.
    button.click();
    await settle();
    assert.equal(started, 0);
    assert.equal(looks, 2);
    assert.equal(find("data-roster-start").disabled, true);
    assert.equal(
      find("data-loop-readiness").getAttribute("data-loop-readiness"),
      "unknown",
    );
  } finally {
    Date.now = real;
  }
});

test("a redraw shows no release that is too old", async () => {
  const real = Date.now;
  try {
    const { find } = setup();
    await settle();
    Date.now = () => real() + 61_000;
    find("data-roster-confirm").click();
    assert.equal(find("data-roster-start").disabled, true);
    assert.equal(
      find("data-loop-readiness").getAttribute("data-loop-readiness"),
      "unknown",
    );
  } finally {
    Date.now = real;
  }
});

test("a check of a dialyzer ends when another patient is chosen", async () => {
  const answers: ((value: unknown) => void)[] = [];
  const { find, page } = setup({
    checkDialyzer: () => new Promise((resolve) => answers.push(resolve)),
  });
  const good = {
    serial: { serial: "GOOD", uses: 0, max_uses: 1, owner: "OPERATOR" },
    problem: null,
    day: "2026-12-01",
  };
  const answer = () => page.querySelector("[data-roster-dialyzer-answer]");
  const check = (): void => {
    find("data-roster-dialyzer").value = "GOOD";
    find("data-roster-dialyzer-check").click();
  };
  await settle();
  check();
  answers[0]!(good);
  await settle();
  assert.ok(answer());
  // While the next one is asked, the last answer is about another dialyzer.
  check();
  assert.equal(answer(), null);
  find('data-session-id="C"').click();
  find('data-session-id="A"').click();
  answers[1]!(good);
  await settle();
  assert.equal(answer(), null);
});

test("a choice of lots belongs to the code that was looked up", async () => {
  const lots = [
    { lot_id: "lot-1", lot_code: "X", item_id: "i-1", item_code: "BL" },
    { lot_id: "lot-2", lot_code: "X", item_id: "i-2", item_code: "AVF" },
  ];
  let found: () => Promise<unknown> = async () => ({ lots });
  const { find, page, change } = setup({ findLots: () => found() });
  await settle();
  const choices = () => page.querySelector("[data-roster-opened-choice]");
  const enter = (code: string): void => {
    find("data-roster-opened-code").value = code;
    find("data-roster-opened-code").dispatchEvent({ type: "input" });
  };
  const look = async (code: string): Promise<void> => {
    enter(code);
    find("data-roster-opened-add").click();
    await settle();
  };
  change("data-roster-opened-kind", "lot");
  await look("X");
  assert.ok(choices());
  // Typing another code does not say that the first one was not used.
  enter("Y");
  assert.ok(choices());
  assert.equal(find("data-roster-opened-code").value, "Y");
  let late: (value: unknown) => void = () => {};
  found = () => new Promise((resolve) => (late = resolve));
  find("data-roster-opened-leave").click();
  assert.equal(choices(), null);
  find("data-roster-opened-add").click();
  late({ lots: [] });
  await settle();
  assert.equal(choices(), null);
  assert.equal(
    find("data-roster-opened-left").getAttribute("data-roster-opened-left"),
    "Y",
  );
});

test("nothing is recorded on a day that only this tablet knows", async () => {
  let stations: (value: unknown) => void = () => {};
  const { find, page } = setup({
    initialServiceDate: undefined,
    patience: 1,
    readStations: () => new Promise((resolve) => (stations = resolve)),
    readRoster: async ({ service_date }: { service_date: string }) => ({
      counts: {},
      sessions: [session("A", service_date)],
      next_cursor: null,
    }),
  });
  await new Promise((resolve) => setTimeout(resolve, 20));
  await settle();
  const close = () => find("data-roster-undelivered-submit");
  assert.equal(close().disabled, true);
  find("data-roster-day-right").click();
  assert.equal(close().disabled, false);
  assert.equal(page.querySelector("[data-roster-day-right]"), null);
  stations({ stations: [station] });
  await settle();
  assert.equal(close().disabled, false);
});

test("the centre can say that the day of the tablet is right", async () => {
  let stations: (value: unknown) => void = () => {};
  const { find, page } = setup({
    initialServiceDate: undefined,
    patience: 1,
    readStations: () => new Promise((resolve) => (stations = resolve)),
    readRoster: async ({ service_date }: { service_date: string }) => ({
      counts: {},
      sessions: [session("A", service_date)],
      next_cursor: null,
    }),
  });
  await new Promise((resolve) => setTimeout(resolve, 20));
  await settle();
  assert.ok(find("data-roster-day-right"));
  stations({ stations: [station], service_date: localDate(new Date()) });
  await settle();
  assert.equal(page.querySelector("[data-roster-day-right]"), null);
  assert.equal(find("data-roster-undelivered-submit").disabled, false);
});

test("an emptied date confirms nothing, and no scan opens on a guessed day", async () => {
  let opened = 0;
  let stations: (value: unknown) => void = () => {};
  let looks = 0;
  const { find, change } = setup({
    initialServiceDate: undefined,
    patience: 1,
    openScan: () => (opened += 1),
    readStations: () =>
      ++looks === 1
        ? new Promise(() => {})
        : new Promise((resolve) => (stations = resolve)),
    readRoster: async ({ service_date }: { service_date: string }) => ({
      counts: {},
      sessions: [{ ...session("A", service_date), state: "started" }],
      next_cursor: null,
    }),
  });
  await new Promise((resolve) => setTimeout(resolve, 20));
  await settle();
  change("data-roster-date", "");
  await settle();
  assert.ok(find("data-roster-day-right"));
  assert.equal(find("data-roster-end-session").disabled, true);
  assert.equal(find("data-roster-open-scan").disabled, true);
  find("data-roster-open-scan").click();
  assert.equal(opened, 0);
  stations({ stations: [station], service_date: "2026-12-02" });
  await settle();
  assert.equal(find("data-roster-date").value, "2026-12-02");
  assert.equal(find("data-roster-open-scan").disabled, false);
});

test("a clock that goes back makes no release younger", async () => {
  const real = Date.now;
  const steady = performance.now.bind(performance);
  try {
    const { find } = setup();
    await settle();
    Date.now = () => real() - 5 * 60_000;
    performance.now = () => steady() + 61_000;
    find("data-roster-confirm").click();
    assert.equal(find("data-roster-start").disabled, true);
  } finally {
    Date.now = real;
    performance.now = steady;
  }
});

test("a release ends when the server said it would", async () => {
  const real = Date.now;
  try {
    const { find } = setup({
      readStations: async () => ({
        stations: [{ ...station, ready_for_seconds: 5 }],
      }),
    });
    await settle();
    find("data-roster-confirm").click();
    assert.equal(find("data-roster-start").disabled, false);
    Date.now = () => real() + 6_000;
    find("data-roster-confirm").click();
    find("data-roster-confirm").click();
    assert.equal(find("data-roster-start").disabled, true);
    assert.equal(
      find("data-loop-readiness").getAttribute("data-loop-readiness"),
      "unknown",
    );
  } finally {
    Date.now = real;
  }
});

test("the end of a release is drawn without a touch", async () => {
  const { find, dispose } = setup({
    readStations: async () => ({
      stations: [{ ...station, ready_for_seconds: 0 }],
    }),
  });
  await settle();
  await new Promise((resolve) => setTimeout(resolve, 120));
  assert.ok(find('data-loop-readiness="unknown"'));
  dispose();
});

test("each station's release ends on screen, not only the first", async () => {
  const { find, dispose } = setup({
    readStations: async () => ({
      stations: [
        { ...station, ready_for_seconds: 1 },
        {
          ...station,
          station_id: "station-2",
          loop_id: "loop-2",
          ready_for_seconds: 0,
        },
      ],
    }),
  });
  await settle();
  assert.ok(find('data-loop-readiness="released"'));
  await new Promise((resolve) => setTimeout(resolve, 1_200));
  assert.ok(find('data-loop-readiness="unknown"'));
  dispose();
});

test("a release ends on screen although the next look hangs", async () => {
  // Without a timer of its own, only a look would draw the end.
  const ends: number[] = [];
  const real = globalThis.setTimeout;
  const { find, dispose } = setup({
    readStations: async () => ({
      stations: [{ ...station, ready_for_seconds: 22 }],
    }),
  });
  try {
    globalThis.setTimeout = ((run: () => void, ms?: number) => {
      if ((ms ?? 0) > 5_000) ends.push(ms!);
      return real(run, ms);
    }) as typeof setTimeout;
    await settle();
    assert.ok(find('data-loop-readiness="released"'));
    assert.equal(ends.length, 1);
    assert.ok(ends[0]! > 21_000 && ends[0]! < 23_000);
  } finally {
    globalThis.setTimeout = real;
    dispose();
  }
});

test("a look that restores a release is drawn, and one that changes nothing is not", async () => {
  let look: () => void = () => {};
  let left = 0;
  const { find, dispose } = setup({
    checkDialyzer: async () => new Promise(() => {}),
    every: (_ms: number, run: () => void) => ((look = run), () => {}),
    readStations: async () => ({
      stations: [{ ...station, ready_for_seconds: left }],
    }),
  });
  await settle();
  await new Promise((resolve) => setTimeout(resolve, 120));
  assert.ok(find('data-loop-readiness="unknown"'));
  // The same time is left again, but counted from now.
  await new Promise((resolve) => setTimeout(resolve, 20));
  left = 3_000;
  look();
  await settle();
  assert.ok(find('data-loop-readiness="released"'));
  const field = find("data-roster-dialyzer");
  left = 2_980;
  look();
  await settle();
  assert.equal(find("data-roster-dialyzer"), field);
  dispose();
});

test("a serial that is half typed survives a new look, but not another patient", async () => {
  let look: () => void = () => {};
  let readiness = "released";
  const { find, dispose, page } = setup({
    checkDialyzer: async () => new Promise(() => {}),
    every: (_ms: number, run: () => void) => ((look = run), () => {}),
    readStations: async () => ({ stations: [{ ...station, readiness }] }),
    readRoster: async ({ service_date }: { service_date: string }) => ({
      counts: {},
      sessions: [session("A", service_date), session("B", service_date)],
      next_cursor: null,
    }),
  });
  await settle();
  const field = find("data-roster-dialyzer");
  field.value = "SER-1";
  field.dispatchEvent({ type: "input" });
  readiness = "held";
  look();
  await settle();
  assert.notEqual(find("data-roster-dialyzer"), field);
  assert.equal(find("data-roster-dialyzer").value, "SER-1");
  page.querySelector('[data-session-id="B"]')?.click();
  await settle();
  assert.equal(find("data-roster-dialyzer").value, "");
  dispose();
});

test("an opened supply that was not added is settled before the booking is closed", async () => {
  const closed: unknown[] = [];
  const { find } = setup({
    closeUndelivered: async (input: unknown) => {
      closed.push(input);
      return {
        session: { ...session("A", "2026-12-01"), state: "missed" },
        receipt: { event_id: "event-1" },
      };
    },
  });
  const type = (name: string, value: string): void => {
    find(name).value = value;
    find(name).dispatchEvent({ type: "input" });
  };
  await settle();
  type("data-roster-undelivered-reason", "ill");
  type("data-roster-opened-code", "L-A");
  find("data-roster-undelivered-submit").click();
  await settle();
  assert.equal(closed.length, 0);
  assert.match(find("data-roster-action-error").textContent, /was not added/);
  type("data-roster-opened-code", "");
  find("data-roster-undelivered-submit").click();
  await settle();
  assert.equal(closed.length, 1);
});

test("a saved file tells which bookings wait, also after a lost answer", async () => {
  const keys: string[] = [];
  let tries = 0;
  const { find, chooseFile } = setup({
    preview: async () => preview("2026-12-01", "sum"),
    commit: async ({ key }: { key: string }) => {
      keys.push(key);
      // The repeat for the details can be lost as well.
      if (++tries < 3) throw new Error("Connection lost");
      return {
        batch: { id: "b", source_date: "2026-12-01", checksum: "sum" },
        bookings: 3,
        waiting: 1,
        receipt: { event_id: "file" },
      };
    },
    readReceipt: async () => ({ event_id: "file" }),
  });
  await settle();
  await chooseFile("day.csv");
  find("data-roster-commit").click();
  await settle();
  find("data-roster-check-commit").click();
  await settle();
  assert.match(find("data-roster-import-notice").textContent, /file/);
  assert.match(find("data-roster-import-error").textContent, /Walk-ins/);
  find("data-roster-check-commit").click();
  await settle();
  assert.match(find("data-roster-import-notice").textContent, /manager/);
  assert.equal(new Set(keys).size, 1);
});

test("no scan opens for a session that changed since the list was read", async () => {
  let reads = 0;
  const { find } = setup({
    openScan: () => {},
    finish: () => Promise.reject(new Error("Connection lost")),
    readReceipt: async () => ({ event_id: "event-1" }),
    readRoster: async () => {
      if (++reads > 1) throw new Error("Connection lost");
      return {
        counts: {},
        sessions: [{ ...session("A", "2026-12-01"), state: "started" }],
        next_cursor: null,
      };
    },
  });
  await settle();
  assert.equal(find("data-roster-open-scan").disabled, false);
  find("data-roster-end-session").click();
  await settle();
  find("data-roster-check-receipt").click();
  await settle();
  assert.equal(find("data-roster-open-scan").disabled, true);
});

test("a session that somebody else changed has to be read again first", async () => {
  const { find } = setup({
    openScan: () => {},
    finish: async () => {
      throw { status: 409, detail: { code: "stale_version" } };
    },
    readRoster: async () => ({
      counts: {},
      sessions: [{ ...session("A", "2026-12-01"), state: "started" }],
      next_cursor: null,
    }),
  });
  await settle();
  find("data-roster-end-session").click();
  await settle();
  assert.equal(find("data-roster-open-scan").disabled, true);
  find("data-roster-refresh").click();
  await settle();
  assert.equal(find("data-roster-open-scan").disabled, false);
});

test("a hold that a command overtook leaves no release on screen meanwhile", async () => {
  let tick: () => void = () => {};
  const answers: ((value: unknown) => void)[] = [];
  const running = { ...session("A", "2026-12-01"), state: "started" };
  const { find } = setup({
    readStations: () =>
      answers.length === 0 && answers.push(() => {})
        ? Promise.resolve({ stations: [station] })
        : new Promise((resolve) => answers.push(resolve)),
    readRoster: async () => ({
      counts: {},
      sessions: [running, session("C", "2026-12-01")],
      next_cursor: null,
    }),
    every: (_: number, action: () => void) => {
      tick = action;
      return () => {};
    },
    finish: async () => ({
      session: { ...running, state: "completed", version: 2 },
      receipt: { event_id: "event-1" },
    }),
  });
  await settle();
  tick();
  find("data-roster-end-session").click();
  await settle();
  answers[1]!({ stations: [{ ...station, readiness: "held" }] });
  await settle();
  // The second look still hangs.
  find('data-session-id="C"').click();
  find("data-roster-confirm").click();
  assert.equal(find("data-roster-start").disabled, true);
  // Nobody knows whether this one was read before the hold.
  answers[2]!({ stations: [station] });
  await settle();
  assert.equal(find("data-roster-start").disabled, true);
  answers[3]!({ stations: [station] });
  await settle();
  assert.equal(find("data-roster-start").disabled, false);
});

test("a slow look that finds a hold counts although a newer one is on its way", async () => {
  let tick: () => void = () => {};
  const answers: ((value: unknown) => void)[] = [];
  const { find } = setup({
    readStations: () =>
      answers.length === 0 && answers.push(() => {})
        ? Promise.resolve({ stations: [station] })
        : new Promise((resolve) => answers.push(resolve)),
    every: (_: number, action: () => void) => {
      tick = action;
      return () => {};
    },
  });
  await settle();
  find("data-roster-confirm").click();
  tick();
  tick();
  answers[1]!({ stations: [{ ...station, readiness: "held" }] });
  await settle();
  find('data-loop-readiness="held"');
  assert.equal(find("data-roster-start").disabled, true);
  // Nobody knows whether this one was read before the hold. One asked later decides.
  answers[2]!({ stations: [station] });
  await settle();
  find('data-loop-readiness="held"');
  answers[3]!({ stations: [station] });
  await settle();
  find('data-loop-readiness="released"');
});

test("a hold that arrives after a newer release is not lost", async () => {
  let tick: () => void = () => {};
  const answers: ((value: unknown) => void)[] = [];
  const { find } = setup({
    readStations: () =>
      answers.length === 0 && answers.push(() => {})
        ? Promise.resolve({ stations: [station] })
        : new Promise((resolve) => answers.push(resolve)),
    every: (_: number, action: () => void) => {
      tick = action;
      return () => {};
    },
  });
  await settle();
  find("data-roster-confirm").click();
  tick();
  find("data-roster-refresh").click();
  await settle();
  answers[2]!({ stations: [station] });
  await settle();
  assert.equal(find("data-roster-start").disabled, false);
  // It was asked first, but it may have been read last.
  answers[1]!({ stations: [{ ...station, readiness: "held" }] });
  await settle();
  find('data-loop-readiness="unknown"');
  assert.equal(find("data-roster-start").disabled, true);
  answers[3]!({ stations: [station] });
  await settle();
  assert.equal(find("data-roster-start").disabled, false);
  assert.equal(answers.length, 4);
});

test("a late answer to a start never undoes what was read since", async () => {
  let answer: (value: unknown) => void = () => {};
  let receipt: (value: unknown) => void = () => {};
  let version = 1;
  const states = ["draft", "started", "completed"];
  const { find, page, chooseFile } = setup({
    preview: async () => preview("2026-12-01", "sum"),
    commit: async () => lost(),
    readReceipt: () => new Promise((resolve) => (receipt = resolve)),
    readRoster: async () => ({
      counts: { [states[version - 1]!]: 1 },
      sessions: [
        {
          ...session("A", "2026-12-01"),
          version,
          state: states[version - 1],
        },
      ],
      next_cursor: null,
    }),
    start: () => new Promise((resolve) => (answer = resolve)),
  });
  await settle();
  await chooseFile("register.csv");
  find("data-roster-commit").click();
  await settle();
  find("data-roster-check-commit").click();
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  // Started, and then finished on another tablet, while this answer is delayed.
  version = 3;
  receipt({ event_id: "event-9" });
  await settle();
  answer({
    session: { ...session("A", "2026-12-01"), state: "started", version: 2 },
    receipt: { event_id: "event-1" },
  });
  await settle();
  find('data-count-completed="1"');
  assert.equal(page.querySelector("[data-roster-end-session]"), null);
});

test("an older look never brings a release back after a newer one failed", async () => {
  let tick: () => void = () => {};
  const asked: { yes: (value: unknown) => void; no: () => void }[] = [];
  const { find } = setup({
    readStations: () =>
      asked.length === 0 && asked.push({ yes: () => {}, no: () => {} })
        ? Promise.resolve({ stations: [station] })
        : new Promise((yes, fail) =>
            asked.push({ yes, no: () => fail(new Error("Connection lost")) }),
          ),
    every: (_: number, action: () => void) => {
      tick = action;
      return () => {};
    },
  });
  await settle();
  find("data-roster-confirm").click();
  tick();
  find("data-roster-refresh").click();
  asked[2]!.no();
  await settle();
  asked[1]!.yes({ stations: [station] });
  await settle();
  find('data-loop-readiness="unknown"');
  assert.equal(find("data-roster-start").disabled, true);
});

test("a late answer to an end never hides a dialyzer that was scanned since", async () => {
  let answer: (value: unknown) => void = () => {};
  let receipt: (value: unknown) => void = () => {};
  const ended = (revision: number, reasons: string[]) => ({
    ...session("A", "2026-12-01"),
    state: "completed",
    version: 3,
    disposition: { revision, status: "review", review_reasons: reasons },
  });
  let listed: unknown = {
    ...session("A", "2026-12-01"),
    state: "started",
    version: 2,
  };
  const { find, page, chooseFile } = setup({
    preview: async () => preview("2026-12-01", "sum"),
    commit: async () => lost(),
    readReceipt: () => new Promise((resolve) => (receipt = resolve)),
    readRoster: async () => ({
      counts: {},
      sessions: [listed],
      next_cursor: null,
    }),
    finish: () => new Promise((resolve) => (answer = resolve)),
  });
  await settle();
  await chooseFile("register.csv");
  find("data-roster-commit").click();
  await settle();
  find("data-roster-check-commit").click();
  find("data-roster-end-session").click();
  listed = ended(2, []);
  receipt({ event_id: "event-9" });
  await settle();
  answer({
    session: ended(1, ["missing_scan"]),
    receipt: { event_id: "event-1" },
  });
  await settle();
  assert.match(page.textContent, /event-1/);
  assert.doesNotMatch(page.textContent, /no dialyzer/i);
});

test("opened supplies are there again after a look at another patient or screen", async () => {
  const openedSupplies = new Map();
  const { find, page, dispose } = setup({ ...opening, openedSupplies });
  await settle();
  const code = find("data-roster-opened-code");
  code.value = "DZ-3";
  code.dispatchEvent({ type: "input" });
  find("data-roster-opened-add").click();
  await settle();
  find('data-session-id="A"').click();
  assert.match(page.textContent, /DZ-3/);
  find('data-session-id="C"').click();
  assert.doesNotMatch(page.textContent, /DZ-3/);
  find('data-session-id="A"').click();
  assert.match(page.textContent, /DZ-3/);
  dispose();
  const sent: { body: { opened: unknown[] } }[] = [];
  const again = setup({
    ...opening,
    openedSupplies,
    closeUndelivered: async (input: (typeof sent)[0]) => {
      sent.push(input);
      return {
        session: {
          ...session("A", "2026-12-01"),
          state: "cancelled",
          version: 2,
        },
        receipt: { event_id: "event-1" },
      };
    },
  });
  await settle();
  const reason = again.find("data-roster-undelivered-reason");
  reason.value = "Patient declined";
  reason.dispatchEvent({ type: "input" });
  again.find("data-roster-undelivered-submit").click();
  await settle();
  assert.equal(sent[0]!.body.opened.length, 1);
  // They are recorded, so nobody is asked about them again.
  again.find('data-session-id="C"').click();
  assert.equal(openedSupplies.size, 0);
});

test("the tablet's store redraws the roster only if something changed", async () => {
  let changed: () => void = () => {};
  const { find } = setup({
    readingsWait: () => false,
    watchHere: (act: () => void) => {
      changed = act;
      return () => {};
    },
  });
  await settle();
  const before = find("data-roster-station-select");
  changed();
  assert.equal(find("data-roster-station-select"), before);
});

test("a supply that is half added stops the start and stays with its patient", async () => {
  let started = 0;
  const { find, change } = setup({
    ...opening,
    start: async () => {
      started += 1;
      return lost();
    },
  });
  await settle();
  change("data-roster-opened-kind", "lot");
  for (const [field, value] of [
    ["data-roster-opened-code", "L-T"],
    ["data-roster-opened-qty", "2"],
  ] as const) {
    find(field).value = value;
    find(field).dispatchEvent({ type: "input" });
  }
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  await settle();
  assert.equal(started, 0);
  find('data-session-id="C"').click();
  find('data-session-id="A"').click();
  assert.equal(find("data-roster-opened-code").value, "L-T");
  assert.equal(find("data-roster-opened-qty").value, "2");
});

test("opened supplies that are scanned faster than the answers are all kept", async () => {
  const answers: (() => void)[] = [];
  const closed: { body: { opened: { lot_id: string }[] } }[] = [];
  const openedSupplies = new Map();
  const operations = {
    openedSupplies,
    findLots: ({ code }: { code: string }) =>
      new Promise((resolve) =>
        answers.push(() =>
          resolve({
            lots:
              code === "none"
                ? []
                : [
                    {
                      lot_id: `lot-${code}`,
                      lot_code: code,
                      item_id: "i",
                      item_code: "I",
                    },
                  ],
          }),
        ),
      ),
    closeUndelivered: async (input: (typeof closed)[0]) => {
      closed.push(input);
      return {
        session: { ...session("A", "2026-12-01"), state: "missed", version: 2 },
        receipt: { event_id: "event-1" },
      };
    },
  };
  let screen = setup(operations);
  const type = (name: string, value: string): void => {
    screen.find(name).value = value;
    screen.find(name).dispatchEvent({ type: "input" });
  };
  const scan = (code: string): void => {
    type("data-roster-opened-code", code);
    screen
      .find("data-roster-opened-code")
      .dispatchEvent({ type: "keydown", key: "Enter" });
  };
  await settle();
  screen.change("data-roster-opened-kind", "lot");
  scan("A");
  const field = screen.find("data-roster-opened-code");
  assert.deepEqual(
    [field.disabled, field.focused, field.value],
    [false, true, ""],
  );
  for (const code of ["none", "B"]) scan(code);
  type("data-roster-opened-code", "half");
  answers.shift()!();
  await settle();
  assert.match(screen.page.textContent, /lot A · qty 1/);
  assert.equal(screen.find("data-roster-opened-code").value, "half");
  type("data-roster-opened-code", "");
  answers.shift()!();
  await settle();
  // Nobody knows this one, so somebody has to decide before B has its turn.
  assert.equal(answers.length, 0);
  const close = async (): Promise<void> => {
    type("data-roster-undelivered-reason", "ill");
    screen.find("data-roster-undelivered-submit").click();
    await settle();
  };
  await close();
  assert.equal(closed.length, 0);
  // Another patient and another screen change nothing about that.
  screen.find('data-session-id="C"').click();
  assert.equal(screen.page.querySelector("[data-roster-opened-left]"), null);
  screen.dispose();
  screen = setup(operations);
  await settle();
  assert.match(
    screen.find("data-roster-opened-left").textContent,
    /none was not added.*B/,
  );
  screen.find("data-roster-opened-leave").click();
  answers.shift()!();
  await settle();
  await close();
  assert.deepEqual(
    closed[0]!.body.opened.map((one) => one.lot_id),
    ["lot-A", "lot-B"],
  );
});

test("saving a roster file forgets no opened supply that still waits", async () => {
  const lot = (code: string, n: number) => ({
    lot_id: `lot-${code}-${n}`,
    lot_code: code,
    item_id: `i-${n}`,
    item_code: `I${n}`,
  });
  const looked: string[] = [];
  let saved: () => void = () => {};
  const screen = setup({
    openedSupplies: new Map(),
    preview: async () => preview("2026-12-01", "sum"),
    commit: () =>
      new Promise((_, reject) => {
        saved = () => reject(new Error("Connection lost"));
      }),
    findLots: async ({ code }: { code: string }) => {
      looked.push(code);
      return {
        lots: code === "A" ? [lot(code, 1), lot(code, 2)] : [lot(code, 1)],
      };
    },
  });
  const scan = (code: string): void => {
    const field = screen.find("data-roster-opened-code");
    field.value = code;
    field.dispatchEvent({ type: "input" });
    field.dispatchEvent({ type: "keydown", key: "Enter" });
  };
  await settle();
  await screen.chooseFile("day.csv");
  screen.change("data-roster-opened-kind", "lot");
  scan("A");
  await settle();
  scan("B");
  screen.find("data-roster-commit").click();
  screen.find("data-roster-opened-choice").click();
  await settle();
  // B still waits, and so does what is scanned while the file is saved.
  scan("C");
  scan("D");
  assert.equal(screen.find("data-roster-opened-code").value, "");
  assert.match(screen.page.textContent, /B, C, D/);
  assert.deepEqual(looked, ["A"]);
  saved();
  await settle();
  assert.deepEqual(looked, ["A", "B", "C", "D"]);
  for (const code of ["A", "B", "C", "D"])
    assert.match(screen.page.textContent, new RegExp(`lot ${code} · qty 1`));
});

test("a second pack of a lot never takes the place of one that failed", async () => {
  let online = false;
  const { find, page, change } = setup({
    findLots: async ({ code }: { code: string }) => {
      if (!online) throw new Error("Connection lost");
      return {
        lots: [
          { lot_id: "lot-1", lot_code: code, item_id: "i-1", item_code: "BL" },
        ],
      };
    },
    readSerial: async ({ serial }: { serial: string }) => {
      if (!online) throw new Error("Connection lost");
      return { serial, lot_code: "X", item_code: "BL" };
    },
  });
  const scan = async (code: string): Promise<void> => {
    const field = find("data-roster-opened-code");
    field.value = code;
    field.dispatchEvent({ type: "input" });
    field.dispatchEvent({ type: "keydown", key: "Enter" });
    await settle();
  };
  const packs = () => page.textContent.match(/lot X · qty 1/g)?.length ?? 0;
  await settle();
  change("data-roster-opened-kind", "lot");
  await scan("X");
  online = true;
  await scan("X");
  assert.equal(packs(), 0);
  find("data-roster-opened-again").click();
  await settle();
  assert.equal(packs(), 2);
  // A label names one unit, so reading it again never counts it twice.
  change("data-roster-opened-kind", "serial");
  online = false;
  await scan("DZ-7");
  online = true;
  await scan("dz-7");
  await scan("DZ-7");
  assert.equal(page.textContent.match(/BL · dz-7|BL · DZ-7/g)?.length, 1);
  assert.equal(page.querySelector("[data-roster-opened-left]"), null);
});

test("the answer about an opened supply never lands on another patient", async () => {
  let reads = 0;
  let list: (value: unknown) => void = () => {};
  let found: (value: unknown) => void = () => {};
  const supplies = new Map<string, { openedAsk: { code: string } | null }>();
  const { find, page } = setup({
    openedSupplies: supplies,
    readRoster: async () => {
      if (++reads === 2) return new Promise((resolve) => (list = resolve));
      return {
        counts: {},
        sessions: [session("A", "2026-12-01"), session("C", "2026-12-01")],
        next_cursor: null,
      };
    },
    findLots: () => new Promise((resolve) => (found = resolve)),
  });
  await settle();
  find("data-roster-refresh").click();
  const kind = find("data-roster-opened-kind");
  kind.value = "lot";
  kind.dispatchEvent({ type: "change" });
  const field = find("data-roster-opened-code");
  field.value = "X";
  field.dispatchEvent({ type: "input" });
  field.dispatchEvent({ type: "keydown", key: "Enter" });
  // The booking of A is gone from this day, so the card of C is shown.
  list({
    counts: {},
    sessions: [session("C", "2026-12-01")],
    next_cursor: null,
  });
  await settle();
  found({
    lots: [{ lot_id: "l", lot_code: "X", item_id: "i", item_code: "BL" }],
  });
  await settle();
  assert.doesNotMatch(page.textContent, /lot X · qty 1/);
  assert.equal(find("data-roster-opened-add").disabled, false);
  assert.equal(page.querySelector("[data-roster-opened-left]"), null);
  assert.equal(supplies.get("A")?.openedAsk?.code, "X");
});

test("opened supplies are settled before a start, and never vanish with one", async () => {
  const started: unknown[] = [];
  let state = "draft";
  const operations = {
    ...opening,
    openedSupplies: new Map(),
    readRoster: async () => ({
      counts: {},
      sessions: [
        { ...session("A", "2026-12-01"), state },
        session("C", "2026-12-01"),
      ],
      next_cursor: null,
    }),
    start: (input: unknown) => {
      started.push(input);
      return lost();
    },
  };
  const { find, page } = setup(operations);
  await settle();
  const code = find("data-roster-opened-code");
  code.value = "DZ-3";
  code.dispatchEvent({ type: "input" });
  find("data-roster-opened-add").click();
  await settle();
  find("data-roster-opened-remove");
  find("data-roster-confirm").click();
  find("data-roster-start").click();
  await settle();
  assert.equal(started.length, 0);
  assert.match(
    find("data-roster-action-error").textContent,
    /still listed as opened/,
  );
  // Somebody starts it on another tablet.
  state = "started";
  find("data-roster-refresh").click();
  await settle();
  find("data-roster-end-session");
  find("data-roster-opened-remove");
  find('data-session-id="C"').click();
  find('data-session-id="A"').click();
  // Another screen or tablet can have recorded them by now.
  assert.match(page.textContent, /Look first at what is recorded/);
  find("data-roster-opened-remove").click();
  assert.equal(page.querySelector("[data-roster-opened-kept]"), null);
  find('data-session-id="C"').click();
  assert.equal(operations.openedSupplies.size, 0);
});
