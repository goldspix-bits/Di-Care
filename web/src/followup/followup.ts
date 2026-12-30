import type {
  BookedSession,
  FollowUp,
  FollowUpList,
  FollowUpWithHistory,
  Incident,
  IncidentRequest,
  PlanRequest,
  ResolveRequest,
  SessionView,
} from "../generated/client.ts";
import { createWork } from "../shell/work.js";
import { fromCode, refusal, toCode } from "../shell/words.js";

export type FollowUpOperations = {
  can: (action: string) => boolean;
  me: string;
  listFollowUps: () => Promise<FollowUpList>;
  readIncident: (input: { incident_id: string }) => Promise<Incident>;
  readSession: (input: { session_id: string }) => Promise<SessionView>;
  readRoster: (input: {
    service_date: string;
    cursor: string | null;
    limit: number;
  }) => Promise<{ sessions: SessionView[]; next_cursor: string | null }>;
  openIncident: (input: {
    key: string;
    body: IncidentRequest;
  }) => Promise<unknown>;
  planFollowUp: (input: {
    follow_up_id: string;
    key: string;
    body: PlanRequest;
  }) => Promise<unknown>;
  resolveFollowUp: (input: {
    follow_up_id: string;
    key: string;
    body: ResolveRequest;
  }) => Promise<unknown>;
  createIdempotencyKey?: () => string;
  now?: () => number;
};

const REFUSALS: Record<string, string> = {
  already_followed: "Somebody follows this session already. Look again.",
  nothing_to_follow: "This session was completed, so nothing is lost.",
  already_resolved: "The care team has ended this follow-up.",
  stale_revision: "Somebody changed this. Look at it again.",
  wrong_replacement:
    "This session cannot replace the original. It has to be the same patient, on the same day or later.",
};
const STATES: Record<FollowUp["state"], string> = {
  open: "Somebody owns the next step",
  proposed: "A new date is proposed, not confirmed",
  rebooked: "Rebooked",
  done: "Done",
  not_needed: "Not needed",
};
const LOST: Record<string, string> = {
  missed: "missed",
  shortened: "shortened",
  cancelled: "cancelled",
};
const named = (session: BookedSession): string =>
  `${session.source_booking_id}, ${session.service_date} ${session.shift_code}`;

type Detail = { follow: FollowUpWithHistory; patient: string | null };

export function mountFollowUps(
  root: HTMLElement,
  operations: FollowUpOperations,
): () => void {
  const { can } = operations;
  const work = createWork(root, {
    render: () => render(),
    look: () => look(),
    refusals: REFUSALS,
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
  });
  const { el, mark, button, input, choice, ownerFields, part } = work;
  const { submit, invalid, moment, result } = work;
  const now = operations.now ?? (() => Date.now());
  const iso = (): string => new Date(now()).toISOString();
  const clock = (at: string): string => new Date(at).toLocaleString();

  let listTurn = 0;
  let detailTurn = 0;
  let dateTurn = 0;
  let list: FollowUpList | null = null;
  let problem: string | null = null;
  let opened: { incident_id: string; follow_up_id: string } | null = null;
  let detail: Detail | null = null;
  let detailProblem: string | null = null;
  let choices: SessionView[] = [];
  const picked = new Set<string>();
  const incident = { reason: "", action: "", owner: "", due: "" };
  const next = { owner: "", due: "", action: "", date: "", session: "" };
  const end = { resolution: "done", reason: "" };
  // The state of the follow-up that the entries below were made for.
  let entered: string | null = null;
  function clearEntries(): void {
    Object.assign(next, {
      owner: "",
      due: "",
      action: "",
      date: "",
      session: "",
    });
    Object.assign(end, { resolution: "done", reason: "" });
    choices = [];
    // A list that was asked for before belongs to what was entered before.
    dateTurn += 1;
    // What is entered next is still for what stands there, until the new state does.
    entered = detail && seenIn(detail.follow);
  }
  const untouched = (): boolean =>
    Object.values(next).every((value) => !value) &&
    end.resolution === "done" &&
    !end.reason;
  // The step and the state of the session that somebody saw when they began.
  const seenIn = (follow: FollowUp): string =>
    `${follow.revision}/${follow.session.state}`;
  const changed = (follow: FollowUp): boolean => entered !== seenIn(follow);

  const wrong = (error: unknown): string =>
    refusal(error, REFUSALS) ?? "No connection to the server.";

  async function loadList(): Promise<void> {
    const turn = ++listTurn;
    try {
      const found = await operations.listFollowUps();
      if (work.closed() || turn !== listTurn) return;
      list = found;
      problem = null;
      // Somebody else may have taken one of them.
      const left = new Set(found.unassigned.map((s) => s.session_id));
      for (const id of [...picked]) if (!left.has(id)) picked.delete(id);
    } catch (error) {
      if (work.closed() || turn !== listTurn) return;
      list = null;
      problem = wrong(error);
    }
    render();
  }

  async function loadDetail(): Promise<void> {
    const turn = ++detailTurn;
    const target = opened;
    if (detail?.follow.follow_up_id !== target?.follow_up_id) detail = null;
    detailProblem = null;
    render();
    if (!target) return;
    try {
      const found = await operations.readIncident(target);
      const follow = found.follow_ups.find(
        (one) => one.follow_up_id === target.follow_up_id,
      );
      if (!follow) throw { status: 404, detail: { code: "not_found" } };
      const patient = can("session.read")
        ? (await operations.readSession(follow.session)).patient_ref
        : null;
      if (work.closed() || turn !== detailTurn) return;
      detail = { follow, patient };
      if (entered === null || untouched()) entered = seenIn(follow);
    } catch (error) {
      if (work.closed() || turn !== detailTurn) return;
      detail = null;
      detailProblem = wrong(error);
    }
    render();
  }

  async function look(): Promise<void> {
    await Promise.all([loadList(), loadDetail()]);
  }

  // Bookings of the same patient on the new date. The server checks them again.
  async function loadChoices(): Promise<void> {
    const turn = ++dateTurn;
    const known = detail;
    choices = [];
    next.session = "";
    render();
    if (!next.date || !known?.patient || !can("roster.read")) return;
    try {
      const found: SessionView[] = [];
      let cursor: string | null = null;
      do {
        const page = await operations.readRoster({
          service_date: next.date,
          cursor,
          limit: 100,
        });
        if (work.closed() || turn !== dateTurn) return;
        found.push(...page.sessions);
        cursor = page.next_cursor;
      } while (cursor);
      choices = found.filter(
        (session) =>
          session.patient_ref === known.patient &&
          session.session_id !== known.follow.session.session_id &&
          session.state !== "missed" &&
          session.state !== "cancelled",
      );
      render();
    } catch (error) {
      if (work.closed() || turn !== dateTurn) return;
      invalid("detail", wrong(error));
    }
  }

  function show(follow: FollowUp): void {
    // Opening it again only looks again. What was entered stays.
    if (opened?.follow_up_id === follow.follow_up_id) {
      void loadDetail();
      return;
    }
    opened = {
      incident_id: follow.incident_id,
      follow_up_id: follow.follow_up_id,
    };
    clearEntries();
    entered = null;
    work.forget("detail");
    void loadDetail();
  }

  function saveIncident(): void {
    const reason = toCode(incident.reason);
    const action = toCode(incident.action);
    if (picked.size === 0)
      return invalid("lost", "Choose at least one session.");
    const due_at = moment(incident.due);
    if (!reason || !action || !incident.owner || !due_at)
      return invalid(
        "lost",
        "Enter what happened, the next step, an owner and a due time.",
      );
    const body = {
      opened_at: iso(),
      reason,
      sessions: [...picked].map((session_id) => ({
        session_id,
        owner_id: incident.owner,
        due_at,
        action,
      })),
    };
    void submit("lost", async (key) => {
      await operations.openIncident({ key, body });
      picked.clear();
      Object.assign(incident, { reason: "", action: "", owner: "", due: "" });
      const many = body.sessions.length;
      return `Saved. ${many === 1 ? "1 session has" : `${many} sessions have`} an owner now.`;
    });
  }

  function savePlan(follow: FollowUp): void {
    const action = toCode(next.action);
    const due_at = moment(next.due);
    if (!action || !next.owner || !due_at)
      return invalid("detail", "Enter the next step, an owner and a due time.");
    const body = {
      planned_at: iso(),
      previous_revision: follow.revision,
      owner_id: next.owner,
      due_at,
      action,
      proposal: next.date
        ? { service_date: next.date, session_id: next.session || null }
        : null,
    };
    void submit("detail", async (key) => {
      await operations.planFollowUp({
        follow_up_id: follow.follow_up_id,
        key,
        body,
      });
      clearEntries();
      return body.proposal
        ? "Saved. The new date is a proposal until the care team confirms it."
        : "Saved. The next step has an owner.";
    });
  }

  function saveEnd(follow: FollowUp): void {
    const reason = toCode(end.reason);
    // A new date asks for a booking of that date, never for the old proposal.
    const replacement = next.date
      ? next.session || null
      : (follow.replacement?.session_id ?? null);
    if (!reason) return invalid("detail", "Enter why this follow-up ends.");
    if (end.resolution === "rebooked" && !replacement)
      return invalid(
        "detail",
        "Choose the booking that replaces the original first.",
      );
    const body = {
      resolved_at: iso(),
      previous_revision: follow.revision,
      resolution: end.resolution as ResolveRequest["resolution"],
      reason,
      session_state: follow.session.state,
      replacement_session_id:
        end.resolution === "rebooked" ? replacement : null,
    };
    void submit("detail", async (key) => {
      await operations.resolveFollowUp({
        follow_up_id: follow.follow_up_id,
        key,
        body,
      });
      clearEntries();
      return "Ended. The original booking and every step stay on record.";
    });
  }

  function alarm(card: HTMLElement, name: string, text: string): void {
    const node = el("p", "dc-work-note dc-work-bad", text);
    node.setAttribute("role", "alert");
    mark(node, name);
    card.appendChild(node);
  }

  function drawLost(): void {
    const busy = work.busy("lost");
    part("lost", [list?.unassigned, problem, list?.more], (card) => {
      card.appendChild(el("h2", undefined, "Lost sessions without an owner"));
      result(card, "lost");
      if (problem) return alarm(card, "list-problem", problem);
      if (!list) {
        card.appendChild(el("p", undefined, "Loading…"));
        return;
      }
      if (list.more)
        card.appendChild(
          el("p", "dc-work-bad-text", "There are more than this list shows."),
        );
      if (list.unassigned.length === 0) {
        card.appendChild(
          el("p", undefined, "Every lost session has an owner."),
        );
        return;
      }
      const rows = el("ul", "dc-work-list");
      for (const session of list.unassigned) {
        const item = el("li", "dc-work-item");
        mark(item, "lost", session.source_booking_id);
        const label = el("label", "dc-work-check");
        const box = el("input");
        box.type = "checkbox";
        box.checked = picked.has(session.session_id);
        box.disabled = busy || !can("followup.record");
        mark(box, "pick", session.source_booking_id);
        box.addEventListener("change", () => {
          if (box.checked) picked.add(session.session_id);
          else picked.delete(session.session_id);
        });
        label.appendChild(box);
        label.appendChild(
          el(
            "span",
            undefined,
            `${named(session)}: ${LOST[session.state] ?? session.state}`,
          ),
        );
        item.appendChild(label);
        rows.appendChild(item);
      }
      card.appendChild(rows);
      if (!can("followup.record")) return;
      const row = el("div", "dc-work-row");
      for (const [text, name] of [
        ["What happened", "reason"],
        ["Next step", "action"],
      ] as const)
        row.appendChild(
          input(
            text,
            `incident-${name}`,
            incident[name],
            (value) => {
              incident[name] = value;
            },
            { disabled: busy, code: true },
          ),
        );
      card.appendChild(row);
      card.appendChild(ownerFields("incident", incident, busy));
      card.appendChild(
        button("Follow these", "save-incident", "true", saveIncident, busy),
      );
    });
  }

  function drawList(): void {
    const rows = list?.follow_ups ?? [];
    const late = rows.map((found) => Date.parse(found.due_at) < now());
    // An unanswered request belongs to the follow-up that is open.
    const busy = work.busy("detail");
    const shows = [rows, late, problem, list === null, opened, busy];
    part("list", shows, (card) => {
      card.appendChild(el("h2", undefined, "Open follow-ups"));
      card.appendChild(
        button("Refresh", "refresh", "true", () => void look(), busy),
      );
      if (problem || !list) return;
      if (rows.length === 0)
        card.appendChild(el("p", undefined, "No open follow-ups."));
      const items = el("ul", "dc-work-list");
      rows.forEach((found, n) => {
        const item = el("li");
        const open = button(
          "",
          "follow",
          found.session.source_booking_id,
          () => show(found),
          busy,
        );
        open.className = "dc-work-choice";
        open.setAttribute(
          "aria-pressed",
          String(found.follow_up_id === opened?.follow_up_id),
        );
        open.appendChild(el("strong", undefined, named(found.session)));
        for (const line of [
          `${STATES[found.state]}. Next: ${fromCode(found.action)}.`,
          `Owner ${found.owner_id}, due ${clock(found.due_at)}${late[n] ? " (overdue)" : ""}.`,
        ])
          open.appendChild(el("div", undefined, line));
        item.appendChild(open);
        items.appendChild(item);
      });
      card.appendChild(items);
    });
  }

  function drawDetail(): void {
    const busy = work.busy("detail");
    const shows = [
      opened,
      detail,
      detailProblem,
      choices,
      next.session,
      end,
      entered,
    ];
    part("detail", shows, (card) => {
      card.appendChild(el("h2", undefined, "Follow-up"));
      result(card, "detail");
      if (detailProblem) return alarm(card, "detail-problem", detailProblem);
      if (!detail) {
        card.appendChild(
          el("p", undefined, opened ? "Loading…" : "Choose a follow-up."),
        );
        return;
      }
      const { follow } = detail;
      const original = el(
        "p",
        undefined,
        `Original: ${named(follow.session)}, ${LOST[follow.session.state] ?? follow.session.state}.`,
      );
      mark(original, "original", follow.session.source_booking_id);
      card.appendChild(original);
      const state = el("p", undefined, `${STATES[follow.state]}.`);
      mark(state, "follow-state", follow.state);
      card.appendChild(state);
      if (follow.replacement) {
        const node = el(
          "p",
          undefined,
          `${follow.state === "rebooked" ? "Replaced by" : "Proposed"}: ${named(follow.replacement)}.`,
        );
        mark(node, "replacement", follow.replacement.source_booking_id);
        card.appendChild(node);
      } else if (follow.proposed_on)
        card.appendChild(
          el("p", undefined, `Proposed for ${follow.proposed_on}.`),
        );
      card.appendChild(el("h3", undefined, "Steps"));
      const steps = el("ul", "dc-work-list");
      for (const step of follow.history) {
        const item = el(
          "li",
          "dc-work-item",
          `${STATES[step.state]}. ${fromCode(step.action)}${step.reason ? `, ${fromCode(step.reason).toLowerCase()}` : ""}. Owner ${step.owner_id}, due ${clock(step.due_at)}. Saved ${clock(step.decided_at)} by ${step.decided_by}.`,
        );
        mark(item, "step", `${step.revision}/${step.state}`);
        steps.appendChild(item);
      }
      card.appendChild(steps);
      if (follow.state !== "open" && follow.state !== "proposed") return;
      const stale = changed(follow);
      if (stale) {
        alarm(
          card,
          "follow-changed",
          "Somebody changed this follow-up or its session after you began. Look at the last step before you go on.",
        );
        card.appendChild(
          button("My entries still hold", "follow-keep", "true", () => {
            entered = seenIn(follow);
            render();
          }),
        );
      }

      if (can("followup.record")) {
        card.appendChild(el("h3", undefined, "Next step"));
        const row = el("div", "dc-work-row");
        row.appendChild(
          input(
            "What has to be done",
            "next-action",
            next.action,
            (value) => {
              next.action = value;
            },
            { disabled: busy, code: true },
          ),
        );
        row.appendChild(
          input(
            "New date (optional)",
            "next-date",
            next.date,
            (value) => {
              next.date = value;
            },
            {
              type: "date",
              disabled: busy,
              changed: () => void loadChoices(),
            },
          ),
        );
        if (choices.length > 0)
          row.appendChild(
            choice(
              "Booking on that date",
              "next-session",
              next.session,
              [
                ["", "Not known yet"],
                ...choices.map((session): [string, string] => [
                  session.session_id,
                  `${session.source_booking_id}, ${session.shift_code}`,
                ]),
              ],
              (value) => {
                next.session = value;
              },
              busy,
            ),
          );
        card.appendChild(row);
        card.appendChild(ownerFields("next", next, busy));
        card.appendChild(
          button(
            "Save next step",
            "save-plan",
            "true",
            () => savePlan(follow),
            busy || stale,
          ),
        );
      }
      if (!can("followup.resolve")) {
        const node = el("p", undefined, "Only the care team can end this.");
        mark(node, "care-team-only");
        card.appendChild(node);
        return;
      }
      card.appendChild(el("h3", undefined, "End this follow-up"));
      const row = el("div", "dc-work-row");
      row.appendChild(
        choice(
          "Result",
          "end-resolution",
          end.resolution,
          [
            ["done", "Done"],
            ["rebooked", "Rebooked"],
            ["not_needed", "Not needed"],
          ],
          (value) => {
            end.resolution = value;
          },
          busy,
        ),
      );
      row.appendChild(
        input(
          "Why",
          "end-reason",
          end.reason,
          (value) => {
            end.reason = value;
          },
          { disabled: busy, code: true },
        ),
      );
      card.appendChild(row);
      card.appendChild(
        button(
          "End follow-up",
          "save-end",
          "true",
          () => saveEnd(follow),
          busy || stale,
        ),
      );
    });
  }

  function render(): void {
    if (work.closed()) return;
    drawLost();
    drawList();
    drawDetail();
  }

  for (const name of ["lost", "list", "detail"]) work.add(name, "dc-work-card");
  render();
  void loadList();
  return work.close;
}
