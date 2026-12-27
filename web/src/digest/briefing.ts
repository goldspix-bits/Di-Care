import type {
  Briefing,
  BriefingDecisionRequest,
  BriefingRequest,
  BriefingView,
} from "../generated/client.ts";
import { createWork } from "../shell/work.js";
import { fromCode, refusal, toCode } from "../shell/words.js";

export type BriefingOperations = {
  me: string;
  digest_id: string;
  canDecide: boolean;
  read: () => Promise<BriefingView>;
  draft: (input: { key: string; body: BriefingRequest }) => Promise<unknown>;
  decide: (input: {
    key: string;
    briefing_id: string;
    body: BriefingDecisionRequest;
  }) => Promise<unknown>;
  createIdempotencyKey?: () => string;
  now?: () => number;
};

/** A short text about the open report. The report never depends on it. */
export function mountBriefing(
  root: HTMLElement,
  operations: BriefingOperations,
): () => void {
  let found: Briefing | null = null;
  let known = false;
  let trouble: string | null = null;
  let latest = 0;
  let why = "";
  const work = createWork(root, {
    render,
    look,
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
    refusals: {
      already_decided: "Somebody decided on this text before.",
      nothing_drafted: "There is no text to decide on.",
    },
  });
  const { el, mark, button, input, part } = work;
  work.add("text", "dc-work-card");
  const at = (): string =>
    new Date((operations.now ?? Date.now)()).toISOString();

  async function look(): Promise<void> {
    const mine = ++latest;
    try {
      const { briefing } = await operations.read();
      if (work.closed() || mine !== latest) return;
      found = briefing;
      known = true;
      trouble = null;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      // Nothing of a text outlives the right to read it.
      found = null;
      trouble = refusal(error) ?? "No answer. The report itself is complete.";
    }
    render();
  }

  function draft(): void {
    const body = { requested_at: at() };
    void work.submit("text", async (key) => {
      await operations.draft({ key, body });
      return "Done. Nothing is shown to others before you approve it.";
    });
  }

  function decide(verdict: "approve" | "reject"): void {
    const reason = toCode(why);
    if (!reason)
      return work.invalid("text", "Enter the reason for your decision.");
    const briefing_id = found!.briefing_id;
    const body = { decided_at: at(), verdict, reason };
    void work.submit("text", async (key) => {
      await operations.decide({ key, briefing_id, body });
      why = "";
      return verdict === "approve"
        ? "Approved. Everybody with this report sees the text now."
        : "Rejected. Nobody else sees the text.";
    });
  }

  function render(): void {
    if (work.closed()) return;
    const busy = work.busy("text");
    part("text", [found, known, trouble, busy], (card) => {
      card.appendChild(el("h2", undefined, "In short"));
      if (trouble) {
        const node = el("p", "dc-work-note dc-work-bad", trouble);
        node.setAttribute("role", "alert");
        card.appendChild(node);
        return;
      }
      if (!known) return;
      work.result(card, "text");
      if (!found)
        card.appendChild(
          el("p", undefined, "There is no text. The report below is complete."),
        );
      else if (found.outcome !== "drafted")
        card.appendChild(
          el(
            "p",
            undefined,
            found.outcome === "refused"
              ? "The last text did not agree with the report, so it was thrown away. The report below is complete."
              : "No text could be written. The report below is complete.",
          ),
        );
      else {
        const state = found.decision
          ? found.decision.verdict === "approve"
            ? `Approved: ${fromCode(found.decision.reason).toLowerCase()}.`
            : `Rejected: ${fromCode(found.decision.reason).toLowerCase()}.`
          : "Drafted by a machine. Nobody checked it yet.";
        const note = el("p", "dc-work-note", state);
        mark(note, "briefing", found.decision?.verdict ?? "open");
        card.appendChild(note);
        const by = el("small", undefined, `Written by ${found.model}.`);
        mark(by, "written-by");
        card.appendChild(by);
        const facts = new Map(found.facts.map((fact) => [fact.fact_id, fact]));
        for (const sentence of found.sentences) {
          const row = el("div", "dc-work-item");
          mark(row, "sentence", sentence.hypothesis ? "guess" : "fact");
          row.appendChild(
            el(
              "p",
              undefined,
              `${sentence.hypothesis ? "Only a guess: " : ""}${sentence.text}`,
            ),
          );
          for (const id of sentence.facts) {
            const fact = facts.get(id);
            if (fact)
              row.appendChild(
                el(
                  "small",
                  undefined,
                  `From the report: ${fromCode(fact.source).toLowerCase()}, ${fact.window}.${fact.fresh ? "" : " This source may be out of date."} `,
                ),
              );
          }
          card.appendChild(row);
        }
        if (operations.canDecide && !found.decision) {
          card.appendChild(
            input("Reason", "why-text", why, (value) => (why = value), {
              disabled: busy,
              code: true,
            }),
          );
          card.appendChild(
            button(
              "Approve the text",
              "text-approve",
              "true",
              () => decide("approve"),
              busy,
            ),
          );
          card.appendChild(
            button(
              "Reject the text",
              "text-reject",
              "true",
              () => decide("reject"),
              busy,
            ),
          );
        }
      }
      if (operations.canDecide)
        card.appendChild(
          button(
            found ? "Write it again" : "Write a short text",
            "text-draft",
            "true",
            draft,
            busy,
          ),
        );
    });
  }
  render();
  void look();
  return work.close;
}
