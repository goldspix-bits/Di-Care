import type {
  Match,
  MatchDecision,
  WalkInRequest,
  WalkInResult,
  WalkIns,
} from "../generated/client.ts";
import { createWork } from "../shell/work.js";
import { fromCode, refusal, toCode } from "../shell/words.js";

type Command<Body> = { key: string; body: Body };
export type WalkInOperations = {
  me: string;
  read: () => Promise<WalkIns>;
  add: (input: Command<WalkInRequest>) => Promise<WalkInResult>;
  decide: (
    input: Command<MatchDecision> & { booking_id: string },
  ) => Promise<unknown>;
  createIdempotencyKey?: () => string;
  now?: () => number;
};

const STATES: Record<string, string> = {
  draft: "Not started",
  started: "Started",
  completed: "Completed",
  shortened: "Shortened",
  cancelled: "Cancelled",
  missed: "Missed",
};
const empty = () => ({
  day: "",
  shift: "",
  patient: "",
  service: "",
  payer: "",
  reason: "",
});

/** Add a patient without a booking, and join the booking that arrives later. */
export function mountWalkIns(
  root: HTMLElement,
  operations: WalkInOperations,
): () => void {
  let view: WalkIns | null = null;
  let trouble: string | null = null;
  let latest = 0;
  let draft = empty();
  const reasons = new Map<string, string>();
  const work = createWork(root, {
    render,
    look,
    refusals: {
      already_booked:
        "This patient is on the roster of that day already. Use that booking.",
      already_decided: "Somebody else decided on this before.",
      walk_in_not_delivered:
        "The walk-in was cancelled or missed. Give the booking its own session.",
      wrong_day: "A walk-in is for today or yesterday.",
    },
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
  });
  const { el, mark, button, part } = work;
  for (const name of ["waiting", "add", "list"]) work.add(name, "dc-work-card");
  const at = () => new Date((operations.now ?? Date.now)()).toISOString();

  async function look(): Promise<void> {
    const mine = ++latest;
    try {
      const found = await operations.read();
      if (work.closed() || mine !== latest) return;
      view = found;
      trouble = null;
      draft.day ||= found.today;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      trouble = refusal(error) ?? "No answer. This list may be out of date.";
    }
    render();
  }

  function add(): void {
    const reason = toCode(draft.reason);
    const patient_ref = draft.patient.trim();
    if (
      !draft.day ||
      !draft.shift ||
      !patient_ref ||
      !draft.service ||
      !draft.payer ||
      !reason
    ) {
      work.invalid("add", "Fill in every field.");
      return;
    }
    const body: WalkInRequest = {
      recorded_at: at(),
      service_date: draft.day,
      shift_code: draft.shift,
      patient_ref,
      booked_service: draft.service,
      payer_code: draft.payer,
      reason,
    };
    void work.submit("add", async (key) => {
      const done = await operations.add({ key, body });
      draft = { ...empty(), day: body.service_date };
      return `${done.source_booking_id} is on the roster now.`;
    });
  }

  function decide(match: Match, verdict: MatchDecision["verdict"]): void {
    const { booking_id } = match;
    const reason = toCode(reasons.get(booking_id) ?? "");
    if (!reason) {
      work.invalid("waiting", "Enter the reason for your decision.");
      return;
    }
    const body: MatchDecision = { decided_at: at(), verdict, reason };
    void work.submit("waiting", async (key) => {
      await operations.decide({ booking_id, key, body });
      reasons.delete(booking_id);
      return verdict === "same"
        ? `${match.source_booking_id} is the walk-in. It stays one session.`
        : `${match.source_booking_id} has its own session on the roster now.`;
    });
  }

  function render(): void {
    if (work.closed()) return;
    const deciding = work.busy("waiting");
    part("waiting", [view?.waiting, trouble, deciding], (card) => {
      card.appendChild(
        el("h2", undefined, "Bookings that may be a walk-in already"),
      );
      work.result(card, "waiting");
      if (trouble) {
        const node = el("p", "dc-work-note dc-work-bad", trouble);
        node.setAttribute("role", "alert");
        mark(node, "trouble");
        card.appendChild(node);
      }
      card.appendChild(button("Look again", "look", "true", () => void look()));
      if (!view) return;
      if (!view.waiting.length)
        card.appendChild(el("p", undefined, "None is waiting."));
      for (const match of view.waiting) {
        const id = match.source_booking_id;
        const row = el("div", "dc-work-item");
        mark(row, "waiting", id);
        row.appendChild(
          el(
            "strong",
            undefined,
            `${id} for ${match.walk_in.patient_ref}, ${match.walk_in.service_date} ${match.shift_code}, ${match.booked_service}, ${match.payer_code}`,
          ),
        );
        row.appendChild(
          el(
            "p",
            undefined,
            `This patient came as ${match.walk_in.source_booking_id} for shift ${match.walk_in.shift_code} (${STATES[match.walk_in.state] ?? match.walk_in.state}). The booking is not on the roster until you decide.`,
          ),
        );
        row.appendChild(
          work.input(
            "Reason",
            `reason-${id}`,
            reasons.get(match.booking_id) ?? "",
            (value) => reasons.set(match.booking_id, value),
            { disabled: deciding, code: true },
          ),
        );
        row.appendChild(
          button(
            "It is the same treatment",
            "same",
            id,
            () => decide(match, "same"),
            deciding,
          ),
        );
        row.appendChild(
          button(
            "It is another treatment",
            "other",
            id,
            () => decide(match, "other"),
            deciding,
          ),
        );
        card.appendChild(row);
      }
    });

    const adding = work.busy("add");
    part(
      "add",
      [view?.today, view?.shifts, view?.services, view?.payers, adding],
      (card) => {
        card.appendChild(
          el("h2", undefined, "Add a patient without a booking"),
        );
        work.result(card, "add");
        if (!view) return;
        const disabled = { disabled: adding };
        card.appendChild(
          work.input("Day", "day", draft.day, (value) => (draft.day = value), {
            ...disabled,
            type: "date",
          }),
        );
        card.appendChild(
          work.input(
            "Patient reference, as on the roster",
            "patient",
            draft.patient,
            (value) => (draft.patient = value),
            disabled,
          ),
        );
        for (const [label, name, options] of [
          ["Shift", "shift", view.shifts],
          ["Service", "service", view.services],
          ["Payer", "payer", view.payers],
        ] as const)
          card.appendChild(
            // Before the first roster there is nothing to choose from.
            options.length
              ? work.choice(
                  label,
                  name,
                  draft[name],
                  [
                    ["", "Choose"],
                    ...options.map((value): [string, string] => [value, value]),
                  ],
                  (value) => (draft[name] = value),
                  adding,
                )
              : work.input(
                  label,
                  name,
                  draft[name],
                  (value) => (draft[name] = value.trim()),
                  disabled,
                ),
          );
        card.appendChild(
          work.input(
            "Why is there no booking?",
            "reason",
            draft.reason,
            (value) => (draft.reason = value),
            { ...disabled, code: true },
          ),
        );
        card.appendChild(
          button("Put on the roster", "add", "true", add, adding),
        );
      },
    );

    part("list", [view?.walk_ins], (card) => {
      if (!view) return;
      card.appendChild(el("h2", undefined, "Walk-ins of the last seven days"));
      if (!view.walk_ins.length)
        card.appendChild(el("p", undefined, "None yet."));
      for (const one of view.walk_ins) {
        const row = el("p", "dc-work-item");
        mark(row, "walk-in", one.patient_ref);
        row.textContent = `${one.source_booking_id}: ${one.patient_ref}, ${one.service_date} ${one.shift_code}. ${STATES[one.state] ?? one.state}. ${fromCode(one.reason)}.${one.linked_booking ? ` Booking ${one.linked_booking}.` : ""}`;
        card.appendChild(row);
      }
    });
  }

  render();
  void look();
  return work.close;
}
