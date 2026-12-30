import assert from "node:assert/strict";
import test from "node:test";
import type { FollowUpWithHistory } from "../generated/client.ts";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { FollowUpOperations } from "./followup.ts";

const { mountFollowUps } = await import("./followup.ts");
const NOW = Date.parse("2026-12-10T08:00:00Z");
const DUE = "2026-12-11T18:00";

const booked = (id: string, state = "missed") => ({
  session_id: `s-${id}`,
  source_booking_id: id,
  service_date: "2026-12-10",
  shift_code: "AM",
  state,
});
function follow(id: string, changes = {}): FollowUpWithHistory {
  const step = {
    revision: 1,
    state: "open",
    owner_id: "nurse",
    due_at: "2026-12-10T07:00:00Z",
    action: "call_family",
    reason: null,
    proposed_on: null,
    decided_by: "nurse",
    decided_at: "2026-12-10T06:00:00Z",
  };
  return {
    follow_up_id: `f-${id}`,
    incident_id: `i-${id}`,
    session: booked(id),
    replacement: null,
    ...step,
    history: [step],
    ...changes,
  } as FollowUpWithHistory;
}

type Changes = Partial<Record<keyof FollowUpOperations, unknown>>;
function setup(changes: Changes = {}, denied: string[] = []) {
  let keys = 0;
  const operations = {
    can: (action: string) => !denied.includes(action),
    me: "person-me",
    createIdempotencyKey: () => `key-${++keys}`,
    now: () => NOW,
    listFollowUps: async () => ({
      as_of: "",
      follow_ups: [follow("A"), follow("B")],
      unassigned: [booked("X"), booked("Y", "shortened")],
      more: false,
    }),
    readIncident: async ({ incident_id }: { incident_id: string }) => ({
      follow_ups: [follow(incident_id.slice(2))],
    }),
    readSession: async () => ({ patient_ref: "P1" }),
    readRoster: async () => ({ sessions: [], next_cursor: null }),
    openIncident: async () => ({}),
    planFollowUp: async () => ({}),
    resolveFollowUp: async () => ({}),
    ...changes,
  } as unknown as FollowUpOperations;
  const { root, page } = createPage();
  const dispose = mountFollowUps(root, operations);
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
  const type = async (name: string, value: string) => {
    const node = at(`field-${name}`);
    assert.ok(node, name);
    node.value = value;
    node.dispatchEvent({ type: "input" });
    node.dispatchEvent({ type: "change" });
    await settle();
  };
  return { page, at, click, type, dispose };
}

test("lost sessions get one owner together, also after a lost answer", async () => {
  const sent: { body: Record<string, unknown> }[] = [];
  const { at, click, type } = setup({
    openIncident: async (input: (typeof sent)[number]) => {
      sent.push(input);
      if (sent.length === 1) throw new Error("lost");
    },
  });
  await settle();
  await click("save-incident");
  assert.match(at("refused", "lost")!.textContent, /at least one/);
  await click("pick", "X");
  await click("pick", "Y");
  await type("incident-reason", "Power failure");
  await type("incident-action", "Call the family");
  await click("save-incident");
  assert.match(at("refused", "lost")!.textContent, /owner/);
  // A due time alone is not enough.
  await type("due-incident", DUE);
  await click("save-incident");
  assert.match(at("refused", "lost")!.textContent, /owner/);
  assert.equal(sent.length, 0);
  await click("owner-me", "incident");
  // Typing and choosing survive the redraws.
  assert.equal(at("pick", "X")!.checked, true);
  await click("save-incident");
  assert.ok(at("unanswered", "lost"));
  await click("retry", "lost");
  assert.deepEqual(sent[1], sent[0]);
  const due_at = new Date(DUE).toISOString();
  const each = { owner_id: "person-me", due_at, action: "call_the_family" };
  assert.deepEqual(sent[0]!.body, {
    opened_at: "2026-12-10T08:00:00.000Z",
    reason: "power_failure",
    sessions: [
      { session_id: "s-X", ...each },
      { session_id: "s-Y", ...each },
    ],
  });
  assert.match(at("saved", "lost")!.textContent, /2 sessions have an owner/);
});

test("a session that somebody else took is not sent again", async () => {
  const sent: { body: { sessions: unknown[] } }[] = [];
  let left = [booked("X"), booked("Y")];
  const { at, click, type } = setup({
    listFollowUps: async () => ({
      follow_ups: [],
      unassigned: left,
      more: false,
    }),
    openIncident: async (input: (typeof sent)[number]) => sent.push(input),
  });
  await settle();
  await click("pick", "X");
  await click("pick", "Y");
  left = [booked("Y")];
  await click("refresh");
  await type("incident-reason", "Power");
  await type("incident-action", "Call");
  await click("owner-me", "incident");
  await type("due-incident", DUE);
  await click("save-incident");
  assert.equal(sent[0]!.body.sessions.length, 1);
  assert.match(at("saved", "lost")!.textContent, /1 session has an owner/);
});

test("a next step without an owner or a due time is not sent", async () => {
  let sent = 0;
  const { at, click, type } = setup({ planFollowUp: async () => (sent += 1) });
  await settle();
  await click("follow", "A");
  await type("next-action", "Call");
  await type("due-next", DUE);
  await click("save-plan");
  assert.match(at("refused", "detail")!.textContent, /owner/);
  await type("due-next", "");
  await click("owner-me", "next");
  await click("save-plan");
  assert.match(at("refused", "detail")!.textContent, /due time/);
  assert.equal(sent, 0);
});

test("a slow list never replaces a newer one", async () => {
  const answers: ((value: unknown) => void)[] = [];
  const { at, click } = setup({
    listFollowUps: () => new Promise((yes) => answers.push(yes)),
  });
  await click("refresh");
  answers[1]!({ follow_ups: [follow("B")], unassigned: [], more: false });
  await settle();
  answers[0]!({ follow_ups: [follow("A")], unassigned: [], more: false });
  await settle();
  assert.ok(at("follow", "B"));
  assert.equal(at("follow", "A"), null);
});

test("the original stays next to a proposal, which is not confirmed", async () => {
  const { page, at, click } = setup({
    readIncident: async () => ({
      follow_ups: [
        follow("A", {
          state: "proposed",
          proposed_on: "2026-12-12",
          replacement: booked("NEW", "draft"),
        }),
      ],
    }),
  });
  await settle();
  assert.match(page.textContent, /\(overdue\)/);
  await click("follow", "A");
  assert.ok(at("original", "A"));
  assert.ok(at("replacement", "NEW"));
  assert.match(at("replacement")!.textContent, /^Proposed/);
  assert.match(at("follow-state")!.textContent, /not confirmed/);
});

test("only bookings of the same patient are offered", async () => {
  const session = (id: string, patient_ref: string, state = "draft") => ({
    ...booked(id, state),
    patient_ref,
  });
  const sent: { body: Record<string, unknown> }[] = [];
  const { at, click, type } = setup({
    readRoster: async ({ cursor }: { cursor: string | null }) =>
      cursor
        ? { sessions: [session("GOOD", "P1")], next_cursor: null }
        : {
            sessions: [
              session("OTHER", "P2"),
              session("A", "P1"),
              session("GONE", "P1", "cancelled"),
              session("GONE2", "P1", "missed"),
            ],
            next_cursor: "more",
          },
    planFollowUp: async (input: (typeof sent)[number]) => sent.push(input),
  });
  await settle();
  await click("follow", "A");
  await type("next-date", "2026-12-12");
  const options = at("field-next-session")!.querySelectorAll("option");
  assert.deepEqual(
    options.map((option) => option.value),
    ["", "s-GOOD"],
  );
  await type("next-session", "s-GOOD");
  await type("next-action", "Confirm date");
  await click("owner-me", "next");
  await type("due-next", DUE);
  await click("save-plan");
  assert.deepEqual(sent[0]!.body, {
    planned_at: "2026-12-10T08:00:00.000Z",
    previous_revision: 1,
    owner_id: "person-me",
    due_at: new Date(DUE).toISOString(),
    action: "confirm_date",
    proposal: { service_date: "2026-12-12", session_id: "s-GOOD" },
  });
});

test("rebooked needs the booking that replaces the original", async () => {
  const sent: { body: Record<string, unknown> }[] = [];
  let found = follow("A");
  const { at, click, type } = setup({
    readIncident: async () => ({ follow_ups: [found] }),
    resolveFollowUp: async (input: (typeof sent)[number]) => {
      sent.push(input);
      found = follow("A", { state: "rebooked", revision: 3 });
    },
  });
  await settle();
  await click("follow", "A");
  await type("end-resolution", "rebooked");
  await type("end-reason", "Family agreed");
  await click("save-end");
  assert.equal(sent.length, 0);
  assert.match(at("refused", "detail")!.textContent, /replaces the original/);
  found = follow("A", {
    state: "proposed",
    revision: 2,
    replacement: booked("NEW", "draft"),
  });
  await click("refresh");
  await click("follow-keep");
  await click("save-end");
  assert.deepEqual(sent[0]!.body, {
    resolved_at: "2026-12-10T08:00:00.000Z",
    previous_revision: 2,
    resolution: "rebooked",
    reason: "family_agreed",
    session_state: "missed",
    replacement_session_id: "s-NEW",
  });
  // Nothing more can be done with it, but it stays readable.
  assert.ok(at("follow-state", "rebooked"));
  assert.equal(at("save-plan"), null);
  assert.equal(at("save-end"), null);
});

test("another result never names a replacement", async () => {
  const sent: { body: Record<string, unknown> }[] = [];
  const { click, type } = setup({
    readIncident: async () => ({
      follow_ups: [
        follow("A", { state: "proposed", replacement: booked("NEW", "draft") }),
      ],
    }),
    resolveFollowUp: async (input: (typeof sent)[number]) => sent.push(input),
  });
  await settle();
  await click("follow", "A");
  await type("end-reason", "Moved away");
  await click("save-end");
  assert.equal(sent[0]!.body.replacement_session_id, null);
  assert.equal(sent[0]!.body.resolution, "done");
});

test("a manager can plan but not end", async () => {
  const { at, click } = setup({}, ["followup.resolve"]);
  await settle();
  await click("follow", "A");
  assert.ok(at("save-plan"));
  assert.ok(at("care-team-only"));
  assert.equal(at("save-end"), null);
  const reader = setup({}, ["followup.resolve", "followup.record"]);
  await settle();
  await reader.click("follow", "A");
  assert.equal(reader.at("save-plan"), null);
  assert.equal(reader.at("save-incident"), null);
  assert.equal(reader.at("pick", "X")!.disabled, true);
});

test("one follow-up never shows under another", async () => {
  let resolve!: (value: unknown) => void;
  const slow = new Promise((yes) => (resolve = yes));
  const { at, click } = setup({
    readIncident: ({ incident_id }: { incident_id: string }) =>
      incident_id === "i-A"
        ? slow
        : Promise.resolve({ follow_ups: [follow("B")] }),
  });
  await settle();
  await click("follow", "B");
  await click("follow", "A");
  assert.equal(at("original"), null);
  await click("follow", "B");
  resolve({ follow_ups: [follow("A")] });
  await settle();
  assert.ok(at("original", "B"));
});

test("while an answer is missing, no other follow-up can be opened", async () => {
  const { at, click, type } = setup({
    planFollowUp: async () => {
      throw new Error("lost");
    },
  });
  await settle();
  await click("follow", "A");
  await type("next-action", "Call");
  await click("owner-me", "next");
  await type("due-next", DUE);
  await click("save-plan");
  assert.ok(at("unanswered", "detail"));
  assert.equal(at("follow", "B")!.disabled, true);
});

test("a failed look leaves no old list", async () => {
  let fail = false;
  const { at, click } = setup({
    listFollowUps: async () => {
      if (fail) throw new Error("offline");
      return {
        follow_ups: [follow("A")],
        unassigned: [booked("X")],
        more: true,
      };
    },
  });
  await settle();
  fail = true;
  await click("refresh");
  assert.ok(at("list-problem"));
  assert.equal(at("lost", "X"), null);
  assert.equal(at("follow"), null);
});

test("a closed view ignores late answers", async () => {
  let resolve!: (value: unknown) => void;
  const { page, dispose } = setup({
    listFollowUps: () => new Promise((yes) => (resolve = yes)),
  });
  dispose();
  resolve({ follow_ups: [], unassigned: [], more: false });
  await settle();
  assert.equal(page.textContent, "");
});

const PROPOSED = {
  state: "proposed",
  proposed_on: "2026-12-14",
  replacement: booked("MON", "draft"),
};

test("a new date without a booking never confirms the old proposal", async () => {
  const sent: { body: Record<string, unknown> }[] = [];
  const { at, click, type } = setup({
    readIncident: async () => ({ follow_ups: [follow("A", PROPOSED)] }),
    resolveFollowUp: async (input: (typeof sent)[number]) => sent.push(input),
  });
  await settle();
  await click("follow", "A");
  await type("next-date", "2026-12-15");
  await type("end-resolution", "rebooked");
  await type("end-reason", "Family agreed");
  await click("save-end");
  assert.equal(sent.length, 0);
  assert.match(at("refused", "detail")!.textContent, /Choose the booking/);
  // Without another date, the proposal itself can be confirmed.
  await type("next-date", "");
  await click("save-end");
  assert.equal(sent[0]!.body.replacement_session_id, "s-MON");
});

test("opening the same follow-up again shows what will be sent", async () => {
  const sent: { body: Record<string, unknown> }[] = [];
  const { at, click, type } = setup({
    resolveFollowUp: async (input: (typeof sent)[number]) => sent.push(input),
  });
  await settle();
  await click("follow", "A");
  await type("end-resolution", "not_needed");
  await click("follow", "A");
  const chosen = at("field-end-resolution")!
    .querySelectorAll("option")
    .find((one: FakeElement) => (one as { selected?: boolean }).selected);
  assert.equal(chosen?.value, "not_needed");
  await type("end-reason", "Moved away");
  await click("save-end");
  assert.equal(sent[0]!.body.resolution, "not_needed");
});

test("a decision made before somebody else's change is not sent for it", async () => {
  let now = follow("A");
  const sent: { body: Record<string, unknown> }[] = [];
  const { at, click, type } = setup({
    readIncident: async () => ({ follow_ups: [now] }),
    resolveFollowUp: async (input: (typeof sent)[number]) => sent.push(input),
  });
  await settle();
  await click("follow", "A");
  await type("end-resolution", "rebooked");
  await type("end-reason", "Family agreed");
  now = follow("A", { ...PROPOSED, revision: 2 });
  await click("refresh");
  assert.match(at("follow-changed")!.textContent, /changed/);
  assert.equal(at("save-end")!.disabled, true);
  await click("follow-keep");
  await click("save-end");
  assert.equal(sent[0]!.body.previous_revision, 2);
});

test("a decision for a session that has changed since is not sent", async () => {
  let now = follow("A", { session: booked("A", "draft") });
  const sent: { body: Record<string, unknown> }[] = [];
  const { at, click, type } = setup({
    readIncident: async () => ({ follow_ups: [now] }),
    resolveFollowUp: async (input: (typeof sent)[number]) => sent.push(input),
  });
  await settle();
  await click("follow", "A");
  await type("end-reason", "Family agreed");
  now = follow("A", { session: booked("A") });
  await click("refresh");
  assert.match(at("follow-changed")!.textContent, /changed/);
  assert.equal(at("save-end")!.disabled, true);
  await click("follow-keep");
  await click("save-end");
  assert.equal(sent[0]!.body.session_state, "missed");
});

test("a decision begun before the answer to a saved step is not sent for a newer one", async () => {
  let answer: (() => void) | null = null;
  let now = follow("A");
  let slow = false;
  const { at, click, type } = setup({
    readIncident: () =>
      slow
        ? new Promise((resolve) => {
            answer = () => resolve({ follow_ups: [now] });
          })
        : Promise.resolve({ follow_ups: [now] }),
  });
  await settle();
  await click("follow", "A");
  await type("next-action", "Call again");
  await click("owner-me", "next");
  await type("due-next", DUE);
  slow = true;
  await click("save-plan");
  // The one from before still stands there.
  await type("end-reason", "Family agreed");
  now = follow("A", { ...PROPOSED, revision: 3 });
  answer!();
  await settle();
  assert.match(at("follow-changed")!.textContent, /changed/);
  assert.equal(at("save-end")!.disabled, true);
});

test("half a date never confirms the old proposal", async () => {
  const sent: { body: Record<string, unknown> }[] = [];
  const { at, click, type } = setup({
    readIncident: async () => ({ follow_ups: [follow("A", PROPOSED)] }),
    resolveFollowUp: async (input: (typeof sent)[number]) => sent.push(input),
  });
  await settle();
  await click("follow", "A");
  await type("end-resolution", "rebooked");
  await type("end-reason", "Family agreed");
  Object.assign(at("field-next-date")!, { validity: { badInput: true } });
  await click("save-end");
  assert.equal(sent.length, 0);
  assert.match(at("refused", "detail")!.textContent, /not complete/);
});

test("half a date is remembered when the form is drawn again", async () => {
  const sent: { body: Record<string, unknown> }[] = [];
  let now = follow("A", PROPOSED);
  const { page, at, click, type } = setup({
    readIncident: async () => ({ follow_ups: [now] }),
    resolveFollowUp: async (input: (typeof sent)[number]) => sent.push(input),
  });
  await settle();
  await click("follow", "A");
  await type("end-resolution", "rebooked");
  await type("end-reason", "Family agreed");
  Object.assign(at("field-next-date")!, { validity: { badInput: true } });
  now = follow("A", { ...PROPOSED, revision: 2 });
  await click("refresh");
  await click("follow-keep");
  assert.match(page.textContent, /date was not complete/);
  await click("save-end");
  assert.equal(sent.length, 0);
  assert.match(at("refused", "detail")!.textContent, /not complete/);
});

test("a slow list of bookings never offers another date's after a save", async () => {
  const answers: ((page: unknown) => void)[] = [];
  const { at, click, type } = setup({
    readRoster: () => new Promise((resolve) => answers.push(resolve)),
  });
  await settle();
  await click("follow", "A");
  await type("next-date", "2026-12-15");
  await type("next-action", "Call again");
  await click("owner-me", "next");
  await type("due-next", DUE);
  await click("save-plan");
  answers[0]!({
    sessions: [{ ...booked("TUE", "draft"), patient_ref: "P1" }],
    next_cursor: null,
  });
  await settle();
  assert.equal(at("field-next-session"), null);
});
