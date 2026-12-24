import type { BotBoard, PhoneRequest } from "../generated/client.ts";
import { people } from "../shell/names.js";
import { createWork } from "../shell/work.js";
import { refusal } from "../shell/words.js";

export type PhoneOperations = {
  me: string;
  read: () => Promise<BotBoard>;
  enrol: (input: { key: string; body: PhoneRequest }) => Promise<unknown>;
  end: (input: {
    key: string;
    phone_id: string;
    body: { ended_at: string };
  }) => Promise<unknown>;
  createIdempotencyKey?: () => string;
  now?: () => number;
};
const COUNTS: Record<string, string> = {
  admitted: "Photos taken in",
  unknown_sender: "From numbers that are not enrolled",
  ended_sender: "From numbers that ended",
  over_limit: "Over the limit of five in one hour",
  group_message: "From groups",
};

/** For a manager: the phones that may send photos, and what the bot refused. */
export function mountPhones(
  root: HTMLElement,
  operations: PhoneOperations,
): () => void {
  let board: BotBoard | null = null;
  let trouble: string | null = null;
  let latest = 0;
  const draft = { number: "", person: "" };
  const work = createWork(root, {
    render,
    look,
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
    refusals: {
      number_in_use: "This number is enrolled already.",
      unknown_person: "This person is not known here.",
      not_enrolled: "This phone was ended before.",
    },
  });
  const { el, mark, button, input, part, pick } = work;
  work.add("enrol", "dc-work-card");
  work.add("phones", "dc-work-card");
  const at = (): string =>
    new Date((operations.now ?? Date.now)()).toISOString();

  async function look(): Promise<void> {
    const mine = ++latest;
    try {
      const answer = await operations.read();
      if (work.closed() || mine !== latest) return;
      board = answer;
      trouble = null;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      trouble = refusal(error) ?? "No answer. This list may be out of date.";
    }
    render();
  }

  function enrol(): void {
    const number = draft.number.replace(/\s/g, "");
    if (!/^\+[1-9][0-9]{7,14}$/.test(number) || !draft.person.trim())
      return work.invalid(
        "enrol",
        "Write the number like +919800000001, and enter the person.",
      );
    const body = {
      enrolled_at: at(),
      number,
      person_id: draft.person.trim(),
    };
    void work.submit("enrol", async (key) => {
      await operations.enrol({ key, body });
      draft.number = draft.person = "";
      return "Enrolled. This phone can send five photos of labels in one hour.";
    });
  }

  function render(): void {
    if (work.closed()) return;
    const saving = work.busy("enrol");
    part("enrol", saving, (card) => {
      card.appendChild(el("h2", undefined, "Enrol a phone"));
      work.result(card, "enrol");
      card.appendChild(
        input(
          "Number",
          "number",
          draft.number,
          (value) => (draft.number = value),
          { disabled: saving },
        ),
      );
      card.appendChild(
        pick(
          "Person",
          "person ID",
          "person",
          draft.person,
          people(),
          (value) => (draft.person = value),
          saving,
        ),
      );
      card.appendChild(button("Enrol", "enrol", "true", enrol, saving));
    });
    const busy = work.busy("phones");
    part("phones", [board, trouble, busy], (card) => {
      card.appendChild(el("h2", undefined, "Phones of this place"));
      if (trouble) {
        const node = el("p", "dc-work-note dc-work-bad", trouble);
        node.setAttribute("role", "alert");
        card.appendChild(node);
      }
      work.result(card, "phones");
      card.appendChild(
        button("Look again", "look", "true", () => void look(), busy),
      );
      if (board && !board.phones.length)
        card.appendChild(el("p", undefined, "No phone is enrolled."));
      for (const phone of board?.phones ?? []) {
        const row = el("div", "dc-work-item");
        mark(
          row,
          "phone",
          `${phone.last_digits}/${phone.ended_at ? "ended" : "active"}`,
        );
        row.appendChild(
          el(
            "p",
            undefined,
            `Number ending in ${phone.last_digits}, person ${phone.person_id}${phone.ended_at ? ". Ended." : ""}`,
          ),
        );
        if (!phone.ended_at)
          row.appendChild(
            button(
              "End",
              "end-phone",
              phone.last_digits,
              () => {
                const body = { ended_at: at() };
                void work.submit("phones", async (key) => {
                  await operations.end({
                    key,
                    phone_id: phone.phone_id,
                    body,
                  });
                  return "Ended. Photos from this phone are refused now.";
                });
              },
              busy,
            ),
          );
        card.appendChild(row);
      }
      if (board?.counts.length) {
        card.appendChild(el("h3", undefined, "Messages in the last 7 days"));
        for (const { outcome, messages } of board.counts) {
          const node = el(
            "p",
            undefined,
            `${COUNTS[outcome] ?? outcome}: ${messages}`,
          );
          mark(node, "messages", `${outcome}/${messages}`);
          card.appendChild(node);
        }
      }
    });
  }
  render();
  void look();
  return work.close;
}
