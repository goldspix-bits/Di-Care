import type {
  PaperEntry,
  PaperList,
  ReviewRequest,
} from "../generated/client.ts";
import { createWork } from "../shell/work.js";
import { fromCode, refusal, toCode } from "../shell/words.js";

export type PaperOperations = {
  me: string;
  canReview: boolean;
  read: () => Promise<PaperList>;
  review: (input: {
    session_id: string;
    key: string;
    body: ReviewRequest;
  }) => Promise<unknown>;
  createIdempotencyKey?: () => string;
  now?: () => number;
};
const clock = (value: string): string => new Date(value).toLocaleString();

/** Compare what was entered after an outage with the numbered paper sheets. */
export function mountPaper(
  root: HTMLElement,
  operations: PaperOperations,
): () => void {
  let entries: PaperEntry[] | null = null;
  let trouble: string | null = null;
  let latest = 0;
  const reasons = new Map<string, string>();
  const work = createWork(root, {
    render,
    look,
    refusals: {
      not_independent:
        "Somebody who did not enter this sheet has to compare it.",
      already_reviewed: "Somebody else compared this sheet before.",
    },
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
  });
  const { el, mark, button, part } = work;
  work.add("paper", "dc-work-card");

  async function look(): Promise<void> {
    const mine = ++latest;
    try {
      const found = await operations.read();
      if (work.closed() || mine !== latest) return;
      entries = [...found.entries];
      trouble = null;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      trouble = refusal(error) ?? "No answer. This list may be out of date.";
    }
    render();
  }
  function decide(entry: PaperEntry, verdict: "confirmed" | "disputed"): void {
    const reason = toCode(reasons.get(entry.session_id) ?? "");
    if (!reason) {
      work.invalid("paper", "Write what you compared, or what differs.");
      return;
    }
    void work.submit("paper", async (key) => {
      await operations.review({
        session_id: entry.session_id,
        key,
        body: {
          reviewed_at: new Date((operations.now ?? Date.now)()).toISOString(),
          verdict,
          reason,
        },
      });
      reasons.delete(entry.session_id);
      return verdict === "confirmed"
        ? `Sheet ${entry.paper_ref} is confirmed.`
        : `Sheet ${entry.paper_ref} is disputed. It stays on this list.`;
    });
  }
  function describe(entry: PaperEntry): HTMLElement {
    const item = el("div", "dc-work-item");
    mark(item, "sheet", entry.paper_ref);
    item.appendChild(
      el(
        "strong",
        undefined,
        `Sheet ${entry.paper_ref}: ${entry.source_booking_id}, ${entry.service_date} ${entry.shift_code}`,
      ),
    );
    item.appendChild(
      el(
        "p",
        undefined,
        `${fromCode(entry.state)}, ${clock(entry.started_at)} to ${clock(entry.ended_at)}, station ${entry.station_id}. Entered ${clock(entry.entered_at)}.`,
      ),
    );
    if (entry.verdict) {
      const verdict = el(
        "p",
        "dc-work-small",
        `${entry.verdict === "confirmed" ? "Confirmed" : "Disputed"}: ${fromCode(entry.reason ?? "")}.`,
      );
      mark(verdict, "verdict", entry.verdict);
      item.appendChild(verdict);
    } else if (!operations.canReview || entry.entered_by === operations.me)
      item.appendChild(
        el("p", "dc-work-small", "Waits for a manager who did not enter it."),
      );
    else {
      const busy = work.busy("paper");
      item.appendChild(
        work.input(
          "What you compared, or what differs",
          `sheet-${entry.paper_ref.toLowerCase()}`,
          reasons.get(entry.session_id) ?? "",
          (value) => reasons.set(entry.session_id, value),
          { disabled: busy, code: true },
        ),
      );
      item.appendChild(
        button(
          "It matches the sheet and the water log",
          "sheet-confirm",
          entry.paper_ref,
          () => decide(entry, "confirmed"),
          busy,
        ),
      );
      item.appendChild(
        button(
          "Something differs",
          "sheet-dispute",
          entry.paper_ref,
          () => decide(entry, "disputed"),
          busy,
        ),
      );
    }
    return item;
  }
  function render(): void {
    if (work.closed()) return;
    part("paper", [entries, trouble], (card) => {
      card.appendChild(el("h2", undefined, "Treatments entered from paper"));
      card.appendChild(
        el(
          "p",
          undefined,
          "Take the numbered sheet and the water log on paper, and compare both.",
        ),
      );
      card.appendChild(
        button("Look again", "sheets-refresh", "true", () => void look()),
      );
      work.result(card, "paper");
      if (trouble) {
        const node = el("p", "dc-work-note dc-work-bad", trouble);
        node.setAttribute("role", "alert");
        card.appendChild(node);
      }
      if (entries && !entries.length)
        card.appendChild(el("p", undefined, "No sheet was entered lately."));
      for (const entry of entries ?? []) card.appendChild(describe(entry));
    });
  }
  render();
  void look();
  return work.close;
}
