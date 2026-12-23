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
      throw new Error("Connection lost");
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
