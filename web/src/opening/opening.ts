import type {
  ItemList,
  OpeningCount,
  OpeningCountRequest,
  OpeningCounts,
  OpeningPost,
  OpeningSignature,
} from "../generated/client.ts";
import { createLines, lineRefusals } from "../receiving/lines.js";
import { createWork } from "../shell/work.js";
import { fromCode, refusal, toCode } from "../shell/words.js";

type Command<Body> = { key: string; body: Body };
export type OpeningOperations = {
  me: string;
  can: (action: string) => boolean;
  // Asks for the second factor. Call it directly from a click.
  confirm: (action: string, object_ref: string) => Promise<string>;
  readItems: () => Promise<ItemList>;
  readCounts: () => Promise<OpeningCounts>;
  record: (input: Command<OpeningCountRequest>) => Promise<unknown>;
  sign: (
    input: Command<OpeningSignature> & { count_id: string },
  ) => Promise<unknown>;
  post: (
    input: Command<OpeningPost> & { count_id: string },
  ) => Promise<unknown>;
  createIdempotencyKey?: () => string;
  now?: () => number;
};
const STATES: Record<OpeningCount["state"], string> = {
  open: "Waits for the centre manager's signature",
  signed: "Signed, and not in stock yet",
  returned: "Returned. Count again and save a new count",
  in_stock: "In stock",
};

/** The first stock of a centre: counted, signed by the centre lead, then posted. */
export function mountOpening(
  root: HTMLElement,
  operations: OpeningOperations,
): () => void {
  let items: ItemList | null = null;
  let view: OpeningCounts | null = null;
  let trouble: string | null = null;
  let latest = 0;
  let answer = "";
  let confirming = false;
  const { can } = operations;
  const counts = can("stock.receive");
  const work = createWork(root, {
    render,
    look,
    refusals: {
      ...lineRefusals,
      already_received: "This count is in stock already.",
      already_signed: "Somebody else decided on this before.",
      lot_already_in_stock:
        "One of these lots is in stock already and would count twice. Correct it with a normal count.",
      not_independent:
        "You counted this, or you cover for the person who did. Somebody else has to sign.",
      not_signed: "This count is not signed.",
    },
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
  });
  const { el, mark, button, part } = work;
  const entry = createLines(work, "opening", () => items, render);
  if (counts) work.add("opening", "dc-work-card");
  work.add("counts", "dc-work-card");
  const at = () => new Date((operations.now ?? Date.now)()).toISOString();

  async function look(): Promise<void> {
    const mine = ++latest;
    try {
      const [found, known] = await Promise.all([
        operations.readCounts(),
        counts ? operations.readItems() : null,
      ]);
      if (work.closed() || mine !== latest) return;
      view = found;
      items = known;
      trouble = null;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      trouble = refusal(error) ?? "No answer. This list may be out of date.";
    }
    render();
  }

  function save(): void {
    if (entry.left()) return;
    const lines = entry.lines();
    if (!lines.length) {
      work.invalid("opening", "Add at least one line.");
      return;
    }
    const body: OpeningCountRequest = { counted_at: at(), lines };
    void work.submit("opening", async (key) => {
      await operations.record({ key, body });
      entry.clear();
      return "The count is saved. It is not in stock until the centre manager signs it and you post it.";
    });
  }

  async function sign(
    count: OpeningCount,
    verdict: OpeningSignature["verdict"],
  ): Promise<void> {
    const reason = toCode(answer);
    if (!reason) {
      work.invalid(
        "counts",
        "Enter how you checked this, or why you return it.",
      );
      return;
    }
    confirming = true;
    work.forget("counts");
    // The provider's window opens here, while the click still counts.
    const asked = operations.confirm(
      "stock.opening.sign",
      `opening/${count.count_id}`,
    );
    render();
    let proof_id: string;
    try {
      proof_id = await asked;
    } catch {
      if (work.closed()) return;
      confirming = false;
      work.invalid(
        "counts",
        "The second factor was not confirmed. Nothing was sent.",
      );
      return;
    }
    if (work.closed()) return;
    confirming = false;
    const body: OpeningSignature = {
      signed_at: at(),
      verdict,
      reason,
      proof_id,
    };
    void work.submit("counts", async (key) => {
      await operations.sign({ count_id: count.count_id, key, body });
      answer = "";
      return verdict === "sign"
        ? "Signed. The warehouse can put it into stock now."
        : "Returned. The warehouse has to count again.";
    });
  }

  function post(count: OpeningCount): void {
    const body: OpeningPost = { posted_at: at() };
    void work.submit("counts", async (key) => {
      await operations.post({ count_id: count.count_id, key, body });
      return "This count is in stock now.";
    });
  }

  function draw(count: OpeningCount, busy: boolean): HTMLElement {
    const row = el("div", "dc-work-item");
    mark(row, "count", count.state);
    row.appendChild(
      el(
        "strong",
        undefined,
        `${new Date(count.recorded_at).toLocaleString()}: ${STATES[count.state]}`,
      ),
    );
    for (const line of count.lines)
      row.appendChild(
        el(
          "p",
          undefined,
          `${line.quantity} ${line.unit} ${line.item_code}${line.unit === line.base_unit ? "" : ` (${line.base_quantity} ${line.base_unit})`}, lot ${line.lot_code}, ${line.expiry ? `expires ${line.expiry}` : "no expiry shown"}, ${line.labels} labels`,
        ),
      );
    if (count.reason)
      row.appendChild(
        el("p", undefined, `Manager: ${fromCode(count.reason).toLowerCase()}.`),
      );
    const actions = el("div", "dc-work-row");
    const id = count.count_id;
    if (count.state === "open" && can("stock.opening.sign")) {
      if (count.counted_by === operations.me)
        row.appendChild(
          el("p", undefined, "You counted this. Somebody else has to sign."),
        );
      else
        for (const [label, verdict] of [
          ["Sign", "sign"],
          ["Return", "return"],
        ] as const)
          actions.appendChild(
            button(label, verdict, id, () => void sign(count, verdict), busy),
          );
    }
    if (count.state === "signed" && counts)
      actions.appendChild(
        button("Put into stock", "post", id, () => post(count), busy),
      );
    row.appendChild(actions);
    return row;
  }

  function render(): void {
    if (work.closed()) return;
    const saving = work.busy("opening");
    if (counts)
      part("opening", [items, entry.shown(), saving], (card) => {
        card.appendChild(el("h2", undefined, "Count the first stock"));
        card.appendChild(
          el(
            "p",
            undefined,
            "Only for what was on the shelf before the first delivery was entered here.",
          ),
        );
        work.result(card, "opening");
        if (!items) return;
        entry.draw(card, saving);
        card.appendChild(
          button("Save the count", "save-count", "true", save, saving),
        );
      });
    const busy = work.busy("counts") || confirming;
    part("counts", [view, trouble, confirming, busy], (card) => {
      card.appendChild(el("h2", undefined, "Opening counts"));
      if (trouble) {
        const node = el("p", "dc-work-note dc-work-bad", trouble);
        node.setAttribute("role", "alert");
        mark(node, "trouble");
        card.appendChild(node);
      }
      card.appendChild(
        button("Look again", "look", "true", () => void look(), busy),
      );
      work.result(card, "counts");
      if (confirming)
        card.appendChild(
          el("p", undefined, "Confirm the second factor in the other window."),
        );
      if (!view) return;
      if (!view.counts.length)
        card.appendChild(el("p", undefined, "None yet."));
      if (
        can("stock.opening.sign") &&
        view.counts.some((count) => count.state === "open")
      )
        card.appendChild(
          work.input(
            "How you checked it, or why you return it",
            "answer",
            answer,
            (value) => (answer = value),
            { disabled: busy, code: true },
          ),
        );
      for (const count of view.counts) card.appendChild(draw(count, busy));
    });
  }

  render();
  void look();
  return work.close;
}
