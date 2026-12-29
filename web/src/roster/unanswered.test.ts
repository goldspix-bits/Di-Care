import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { RosterOperations, SessionView } from "./types.ts";

const { mountRoster, localDate } = await import("./roster.ts");
const DAY = "2026-12-01";

function session(id: string, date = DAY): SessionView {
  return {
    session_id: id,
    booking_id: `booking-${id}`,
    source_booking_id: `SOURCE-${id}`,
    patient_ref: `patient-${id}`,
    service_date: date,
    shift_code: "AM",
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
const lost = () => Promise.reject(new Error("Connection lost"));

function setup(changes: Partial<Record<keyof RosterOperations, unknown>> = {}) {
  let keys = 0;
  const operations = {
    initialServiceDate: DAY,
    createIdempotencyKey: () => `key-${++keys}`,
    now: () => "2026-12-01T08:00:00Z",
    readStations: async () => ({ stations: [station] }),
    readRoster: async () => ({
      counts: {},
      sessions: [session("A"), session("C")],
      next_cursor: null,
    }),
    ...changes,
  } as unknown as RosterOperations;
  const { root, page } = createPage();
  const dispose = mountRoster(root, operations);
  const seen = (name: string) => page.querySelector(`[data-${name}]`);
  const find = (name: string): FakeElement => {
    const node = seen(name);
    assert.ok(node, `${name} is missing`);
    return node;
  };
  const type = (name: string, value: string): void => {
    find(name).value = value;
    find(name).dispatchEvent({ type: "input" });
  };
  const click = async (name: string): Promise<void> => {
    find(name).click();
    await settle();
  };
  return { page, seen, find, type, click, dispose };
}

test("a file and a patient each have their own message", async () => {
  let answer: (value: unknown) => void = () => {};
  const { find, seen, click } = setup({
    preview: async () => ({
      preview: {
        checksum: "sum",
        expected: 1,
        accepted: [{ service_date: DAY }],
        duplicates: [],
        rejected: [],
      },
      last_good_import: null,
    }),
    commit: lost,
    start: lost,
    readReceipt: () => new Promise((resolve) => (answer = resolve)),
  });
  await settle();
  const input = find("roster-file") as FakeElement & { files: unknown };
  input.files = [{ name: "day.csv", text: async () => "day" }];
  input.dispatchEvent({ type: "change" });
  await settle();
  await click("roster-commit");
  find("roster-import-error");
  assert.equal(seen("roster-action-error"), null);
  await click("roster-check-commit");
  await click("roster-confirm");
  await click("roster-start");
  answer({ event_id: "event-file" });
  await settle();
  assert.match(find("roster-import-notice").textContent, /event-file/);
  // The start is still open, and nothing says that it was saved.
  find("roster-action-error");
  assert.equal(seen("roster-action-notice"), null);
  assert.match(find("roster-start").textContent, /Retry/);
});

test("an unanswered cancellation survives another patient and another screen", async () => {
  const sent: unknown[] = [];
  const unanswered = new Map();
  const operations = {
    unanswered,
    readSerial: async () => ({
      serial: "DZ-3",
      lot_code: "L",
      item_code: "DZ",
    }),
    findLots: async () => ({
      lots: [{ lot_id: "lot", lot_code: "L", item_id: "dz", item_code: "DZ" }],
    }),
    closeUndelivered: (input: unknown) => {
      sent.push(input);
      return lost();
    },
  };
  const first = setup(operations);
  await settle();
  first.type("roster-opened-code", "DZ-3");
  await first.click("roster-opened-add");
  first.type("roster-undelivered-reason", "ill");
  await first.click("roster-undelivered-submit");
  await first.click('session-id="C"');
  assert.doesNotMatch(first.page.textContent, /DZ-3/);
  assert.equal(first.seen("roster-check-receipt"), null);
  assert.equal(first.find("roster-undelivered-submit").disabled, false);
  await first.click('session-id="A"');
  assert.match(first.page.textContent, /DZ-3/);
  // It has to go out as it was, so nothing about it can change.
  for (const name of [
    "roster-opened-remove",
    "roster-undelivered-reason",
    "roster-confirm",
    "roster-start",
  ])
    assert.equal(first.find(name).disabled, true, name);
  await first.click("roster-undelivered-submit");
  first.dispose();

  const second = setup(operations);
  await settle();
  assert.match(second.page.textContent, /DZ-3/);
  await second.click("roster-undelivered-submit");
  assert.equal(sent.length, 3);
  assert.deepEqual(sent[1], sent[0]);
  assert.deepEqual(sent[2], sent[0]);
});

test("a command that was running when the screen closed is still known", async () => {
  const unanswered = new Map();
  const keys: string[] = [];
  const start = ({ key }: { key: string }) => {
    keys.push(key);
    return new Promise(() => {});
  };
  const first = setup({ unanswered, start });
  await settle();
  await first.click("roster-confirm");
  await first.click("roster-start");
  first.dispose();
  const second = setup({ unanswered, start });
  await settle();
  assert.match(second.find("roster-start").textContent, /Retry/);
  // The start can still happen, so somebody looks at the chair again.
  assert.equal(second.find("roster-start").disabled, true);
  assert.equal(second.find("roster-send-again").disabled, true);
  await second.click("roster-confirm");
  await second.click("roster-start");
  assert.deepEqual(keys, ["key-1", "key-1"]);
});

test("a retry sends what was sent, also after the roster changed", async () => {
  const sent: { version: number }[] = [];
  let version = 1;
  const { click } = setup({
    start: (input: { version: number }) => {
      sent.push(input);
      return lost();
    },
    readRoster: async () => ({
      counts: {},
      sessions: [{ ...session("A"), version }],
      next_cursor: null,
    }),
  });
  await settle();
  await click("roster-confirm");
  await click("roster-start");
  version = 2;
  await click("roster-refresh");
  await click("roster-confirm");
  await click("roster-start");
  assert.equal(sent.length, 2);
  assert.deepEqual(sent[1], sent[0]);
});

test("a refused sign-in or an unsent reading settles nothing", async () => {
  const errors: unknown[] = [
    new Error("Connection lost"),
    {
      status: 409,
      detail: { code: "readings_unsent", retry: "after_refresh" },
    },
    { status: 403, detail: { code: "access_denied", retry: "never" } },
    { status: 409, detail: { code: "stale_version", retry: "after_refresh" } },
    new Error("Connection lost"),
  ];
  const keys: string[] = [];
  const { click, find } = setup({
    start: async ({ key }: { key: string }) => {
      keys.push(key);
      throw errors.shift();
    },
  });
  await settle();
  const start = async (): Promise<void> => {
    await click("roster-confirm");
    await click("roster-start");
  };
  for (let n = 0; n < 4; n++) await start();
  // Somebody else changed the session, so it is read again before a new command.
  await click("roster-refresh");
  await start();
  // Only the fourth answer came from the command itself.
  assert.deepEqual(keys, ["key-1", "key-1", "key-1", "key-1", "key-2"]);
  assert.match(find("roster-start").textContent, /Retry/);
});

test("the roster does not wait for stations that never answer", async () => {
  const { find, page, click } = setup({
    readStations: () => new Promise(() => {}),
    readRoster: async () => ({
      counts: {},
      sessions: [{ ...session("A"), state: "started" }, session("C")],
      next_cursor: null,
    }),
  });
  await settle();
  assert.match(page.textContent, /patient-A/);
  assert.equal(find("roster-end-session").disabled, false);
  await click('session-id="C"');
  assert.equal(find("roster-undelivered-submit").disabled, false);
  await click("roster-confirm");
  assert.equal(find("roster-start").disabled, true);
});

test("without a day from the centre the roster opens, and is corrected later", async () => {
  const today = localDate(new Date());
  let answer: (value: unknown) => void = () => {};
  const asked: string[] = [];
  const { find } = setup({
    initialServiceDate: undefined,
    patience: 5,
    readStations: () => new Promise((resolve) => (answer = resolve)),
    readRoster: async ({ service_date }: { service_date: string }) => {
      asked.push(service_date);
      return {
        counts: {},
        sessions: [session("A", service_date)],
        next_cursor: null,
      };
    },
  });
  await new Promise((resolve) => setTimeout(resolve, 40));
  await settle();
  assert.deepEqual(asked, [today]);
  assert.equal(find("roster-date").value, today);
  answer({ stations: [station], service_date: "2020-01-02" });
  await settle();
  assert.deepEqual(asked, [today, "2020-01-02"]);
  assert.equal(find("roster-date").value, "2020-01-02");
});

test("a start without an answer shows the station it was sent for", async () => {
  const sent: { body: { station_id: string } }[] = [];
  const { find, seen, click } = setup({
    readStations: async () => ({
      stations: [station, { ...station, station_id: "station-2" }],
    }),
    start: (input: (typeof sent)[number]) => {
      sent.push(input);
      return lost();
    },
  });
  await settle();
  await click("roster-confirm");
  await click("roster-start");
  await click('session-id="C"');
  find("roster-station-select").value = "station-2";
  find("roster-station-select").dispatchEvent({ type: "change" });
  await click('session-id="A"');
  assert.match(find("roster-sent-station").textContent, /station-1/);
  assert.equal(seen("roster-station-select"), null);
  assert.equal(seen("loop-readiness"), null);
  await click("roster-confirm");
  await click("roster-start");
  assert.deepEqual(
    sent.map((one) => one.body.station_id),
    ["station-1", "station-1"],
  );
  // The other patient keeps the other choice.
  await click('session-id="C"');
  assert.equal(seen("roster-sent-station"), null);
  await click("roster-confirm");
  await click("roster-start");
  assert.equal(sent[2]?.body.station_id, "station-2");
});

test("a faulty station cannot start anybody, however good its water is", async () => {
  const { find, click } = setup({
    readStations: async () => ({
      stations: [{ ...station, out_of_service: true }],
    }),
  });
  await settle();
  await click("roster-confirm");
  find('station-ready="false"');
  assert.match(find("station-ready").textContent, /out of service/i);
  assert.equal(find("roster-start").disabled, true);
});

test("a station that was refused as faulty is no longer shown as ready", async () => {
  const { find, click, page } = setup({
    start: async () => {
      throw {
        status: 409,
        detail: { code: "station_out_of_service", retry: "never" },
      };
    },
  });
  await settle();
  await click("roster-confirm");
  await click("roster-start");
  assert.match(page.textContent, /has a fault/);
  await click('session-id="C"');
  await click("roster-confirm");
  find('station-ready="false"');
  assert.equal(find("roster-start").disabled, true);
});

test("no other file replaces one whose answer is missing", async () => {
  const sent: unknown[] = [];
  let answered = false;
  const { find, click } = setup({
    preview: async () => ({
      preview: {
        checksum: "sum",
        expected: 1,
        accepted: [{ service_date: DAY }],
        duplicates: [],
        rejected: [],
      },
      last_good_import: null,
    }),
    commit: (input: unknown) => {
      sent.push(input);
      if (!answered) return lost();
      return Promise.reject({
        status: 409,
        detail: { code: "checksum_mismatch", retry: "never" },
      });
    },
  });
  await settle();
  const choose = async (name: string) => {
    const input = find("roster-file") as FakeElement & { files: unknown };
    input.files = [{ name, text: async () => name }];
    input.dispatchEvent({ type: "change" });
    await settle();
  };
  await choose("day.csv");
  await click("roster-commit");
  assert.equal(find("roster-file").disabled, true);
  assert.equal(find("roster-replace").disabled, true);
  await choose("other.csv");
  find("roster-check-commit");
  await click("roster-commit");
  assert.equal(sent.length, 2);
  assert.deepEqual(sent[1], sent[0]);
  answered = true;
  await click("roster-commit");
  assert.equal(find("roster-file").disabled, false);
});

test("another station never takes the place of the chosen one", async () => {
  let stations = [station, { ...station, station_id: "station-2" }];
  const { find, seen, click } = setup({
    readStations: async () => ({ stations }),
  });
  await settle();
  find("roster-station-select").value = "station-2";
  find("roster-station-select").dispatchEvent({ type: "change" });
  await click("roster-confirm");
  stations = [station];
  await click("roster-refresh");
  assert.equal(seen("station-ready"), null);
  assert.equal(find("roster-start").disabled, true);
});

test("a file without an answer is still there after leaving the screen", async () => {
  const sent: unknown[] = [];
  const operations = {
    unansweredFile: new Map(),
    preview: async () => ({
      preview: {
        checksum: "sum",
        expected: 1,
        accepted: [{ service_date: DAY }],
        duplicates: [],
        rejected: [],
      },
      last_good_import: null,
    }),
    commit: async (input: unknown) => {
      sent.push(input);
      if (sent.length === 1) throw new Error("Connection lost");
      return {
        batch: { id: "batch" },
        bookings: 1,
        receipt: { event_id: "e" },
      };
    },
  };
  const first = setup(operations);
  await settle();
  const file = first.find("roster-file") as FakeElement & { files: unknown };
  file.files = [{ name: "day.csv", text: async () => "the bookings" }];
  file.dispatchEvent({ type: "change" });
  await settle();
  await first.click("roster-commit");
  first.dispose();

  const second = setup(operations);
  await settle();
  assert.equal(second.find("roster-file").disabled, true);
  second.find("roster-check-commit");
  await second.click("roster-commit");
  assert.equal(sent.length, 2);
  assert.deepEqual(sent[1], sent[0]);
  second.dispose();
  // It has its answer, so nothing of it comes back.
  const third = setup(operations);
  await settle();
  assert.equal(third.find("roster-file").disabled, false);
});

test("a repeat says for whom it is, also when the roster cannot be read", async () => {
  const unanswered = new Map();
  let online = true;
  const changes = {
    unanswered,
    readRoster: async () => {
      if (!online) throw new Error("Connection lost");
      return {
        counts: {},
        sessions: [{ ...session("A"), state: "started" }],
        next_cursor: null,
      };
    },
    finish: lost,
  };
  const first = setup(changes);
  await settle();
  await first.click("roster-end-session");
  first.dispose();
  online = false;
  const second = setup({ ...changes, initialSessionId: "A" });
  await settle();
  assert.ok(second.find("roster-send-again"));
  const text = second.find("roster-sent-command").textContent;
  assert.match(text, /SOURCE-A on 2026-12-01, Completed/);
  second.dispose();
});

test("a session that ended meanwhile does not say that nothing was saved", async () => {
  const keys: string[] = [];
  const { click, find } = setup({
    start: async ({ key }: { key: string }) => {
      keys.push(key);
      throw { status: 401, detail: { code: "login_required", retry: "never" } };
    },
  });
  await settle();
  await click("roster-confirm");
  await click("roster-start");
  assert.match(find("roster-start").textContent, /Retry/);
  await click("roster-confirm");
  await click("roster-start");
  assert.deepEqual(keys, ["key-1", "key-1"]);
});

test("coming back to a patient needs a new look at who is in the chair", async () => {
  let refused = false;
  const { find, type, click, seen } = setup({
    unanswered: new Map(),
    closeUndelivered: () =>
      refused
        ? Promise.reject({
            status: 409,
            detail: { code: "unknown_lot", retry: "never" },
          })
        : lost(),
  });
  await settle();
  await click("roster-confirm");
  type("roster-undelivered-reason", "ill");
  await click("roster-undelivered-submit");
  await click('session-id="C"');
  await click('session-id="A"');
  refused = true;
  await click("roster-send-again");
  assert.equal(seen("roster-send-again"), null);
  assert.equal(find("roster-start").disabled, true);
  await click("roster-confirm");
  assert.equal(find("roster-start").disabled, false);
});

test("a station that was gone for a moment is chosen and confirmed again", async () => {
  const other = { ...station, station_id: "station-2" };
  let stations = [station, other];
  const { find, click, page } = setup({
    readStations: async () => ({ stations }),
  });
  await settle();
  const choice = find("roster-station-select");
  choice.value = "station-2";
  choice.dispatchEvent({ type: "change" });
  await click("roster-confirm");
  assert.equal(find("roster-start").disabled, false);
  stations = [station];
  await click("roster-refresh");
  assert.equal(find("roster-start").disabled, true);
  stations = [station, other];
  await click("roster-refresh");
  assert.equal(find("roster-start").disabled, true);
  assert.equal(find("roster-confirm").disabled, true);
  assert.match(page.textContent, /Choose/);
});

test("a late list without the confirmed station ends the confirmation", async () => {
  let tick: () => void = () => {};
  const other = { ...station, station_id: "station-2" };
  const answers: ((value: unknown) => void)[] = [];
  const both = { stations: [station, other] };
  const { find, click } = setup({
    readStations: () =>
      answers.length === 0 && answers.push(() => {})
        ? Promise.resolve(both)
        : new Promise((resolve) => answers.push(resolve)),
    every: (_: number, action: () => void) => ((tick = action), () => {}),
  });
  await settle();
  const choice = find("roster-station-select");
  choice.value = "station-2";
  choice.dispatchEvent({ type: "change" });
  await click("roster-confirm");
  tick();
  await click("roster-refresh");
  answers[2]!(both);
  await settle();
  assert.equal(find("roster-start").disabled, false);
  answers[1]!({ stations: [station] });
  await settle();
  answers[3]?.(both);
  await settle();
  assert.equal(find("roster-start").disabled, true);
  assert.equal(find("roster-confirm").disabled, true);
});

test("a start without an answer is confirmed again when the list cannot be read", async () => {
  const unanswered = new Map();
  let online = true;
  let sent = 0;
  const changes = {
    unanswered,
    start: () => {
      sent += 1;
      return lost();
    },
    readRoster: async () => {
      if (!online) throw new Error("Connection lost");
      return { counts: {}, sessions: [session("A")], next_cursor: null };
    },
  };
  const first = setup(changes);
  await settle();
  await first.click("roster-confirm");
  await first.click("roster-start");
  first.dispose();
  online = false;
  const second = setup({ ...changes, initialSessionId: "A" });
  await settle();
  assert.equal(second.find("roster-send-again").disabled, true);
  // The chair to look at is named.
  assert.match(second.find("roster-sent-command").textContent, /station-1/);
  await second.click("roster-confirm");
  await second.click("roster-send-again");
  assert.equal(sent, 2);
});

test("a start without an answer is confirmed again after its station was gone", async () => {
  let stations = [station];
  const { find, click } = setup({
    readStations: async () => ({ stations }),
    start: lost,
  });
  await settle();
  await click("roster-confirm");
  await click("roster-start");
  // Somebody else can sit there by the time it is sent again.
  assert.equal(find("roster-send-again").disabled, true);
  await click("roster-confirm");
  assert.equal(find("roster-send-again").disabled, false);
  stations = [];
  await click("roster-refresh");
  // Nobody can say who sits at a station that is not there.
  assert.equal(find("roster-confirm").disabled, true);
  stations = [station];
  await click("roster-refresh");
  assert.equal(find("roster-send-again").disabled, true);
  await click("roster-confirm");
  assert.equal(find("roster-send-again").disabled, false);
});

test("a start without an answer names its station while the session runs", async () => {
  let state = "draft";
  const { find, click } = setup({
    readRoster: async () => ({
      counts: {},
      sessions: [{ ...session("A"), state }],
      next_cursor: null,
    }),
    start: lost,
  });
  await settle();
  await click("roster-confirm");
  await click("roster-start");
  state = "started";
  await click("roster-refresh");
  assert.match(find("roster-sent-command").textContent, /station-1/);
});

test("the totals belong to the sessions that are listed", async () => {
  const pages = [
    {
      counts: { draft: 1, started: 0 },
      sessions: [session("A")],
      next_cursor: "2",
    },
    // Another tablet started it before the second page was read.
    { counts: { draft: 0, started: 1 }, sessions: [], next_cursor: null },
  ];
  const { find } = setup({ readRoster: async () => pages.shift() });
  await settle();
  assert.ok(find('count-draft="1"'));
  assert.ok(find('count-started="0"'));
});

test("a start without an answer shows what stops its station by now", async () => {
  let stations: unknown[] = [station];
  const { find, seen, click } = setup({
    readStations: async () => ({ stations }),
    start: lost,
  });
  await settle();
  await click("roster-confirm");
  await click("roster-start");
  assert.equal(seen("roster-sent-stopped"), null);
  stations = [{ ...station, readiness: "held" }];
  await click("roster-refresh");
  assert.match(find("roster-sent-stopped").textContent, /station-1/);
  // The first try can be saved already, and a repeat is how to learn it.
  assert.match(find("roster-sent-stopped").textContent, /Check receipt first/);
});
