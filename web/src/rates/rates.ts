import type {
  RateBoard,
  RateChange,
  RateDecisionRequest,
  RateEndRequest,
  RatePrice,
  RateRequest,
  ServiceRate,
} from "../generated/client.ts";
import { createWork } from "../shell/work.js";
import { fromCode, refusal, toCode } from "../shell/words.js";
import { hasHundredths } from "../shell/amount.js";
import { minor, money } from "./money.js";

type Command<Body> = { key: string; body: Body };
export type RateOperations = {
  me: string;
  can: (action: string) => boolean;
  // Asks for the second factor. Call it directly from a click.
  confirm: (
    action: "finance.rate.decide",
    object_ref: string,
  ) => Promise<string>;
  read: () => Promise<RateBoard>;
  add: (input: Command<RateRequest>) => Promise<unknown>;
  price: (input: Command<RatePrice> & { rate_id: string }) => Promise<unknown>;
  end: (
    input: Command<RateEndRequest> & { rate_id: string },
  ) => Promise<unknown>;
  decide: (
    input: Command<RateDecisionRequest> & { change_id: string },
  ) => Promise<unknown>;
  createIdempotencyKey?: () => string;
  now?: () => number;
};
type Line = Pick<
  ServiceRate,
  "setting" | "payer" | "contract" | "package" | "service"
>;

const OWNERS = {
  FIRST: "New dialyzer",
  REPEAT: "Reused dialyzer",
  BYO: "Dialyzer of the patient",
} as const;
const FIELDS = [
  ["payer", "Payer"],
  ["contract", "Contract"],
  ["package", "Package"],
  ["service", "Service code"],
  ["setting", "Care setting"],
] as const;
const nameOf = (line: Line): string =>
  `${line.payer}, ${line.service} (${line.contract}, ${line.package}, ${line.setting})`;
const days = (from: string, until: string | null): string =>
  until ? `from ${from}, until the day before ${until}` : `from ${from} on`;

/** Rates of this billing entity. One person asks for a change, another one decides. */
export function mountRates(
  root: HTMLElement,
  operations: RateOperations,
): () => void {
  const { can } = operations;
  let board: RateBoard | null = null;
  let trouble: string | null = null;
  let latest = 0;
  let confirming = false;
  let why = "";
  const draft = {
    target: "",
    kind: "price",
    amount: "",
    from: "",
    until: "",
    source: "",
    inclusions: "",
    payer: "",
    contract: "",
    package: "",
    service: "",
    setting: "centre",
    disposition: "FIRST",
    currency: "INR",
  };
  const work = createWork(root, {
    render,
    look,
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
    refusals: {
      rate_overlap: "Another rate covers some of these days. Look again.",
      rate_already_used:
        "A rate can change from today on. Past days keep their price.",
      already_requested: "A change of this rate waits for a decision already.",
      already_decided: "Somebody decided this before.",
      not_independent: "Somebody else has to decide this.",
      step_up_required: "Confirm with your second factor again.",
      entity_required: "Choose a place with a billing entity first.",
    },
  });
  const { el, mark, button, input, choice, part } = work;
  work.add("changes", "dc-work-card");
  if (can("finance.rate.request")) work.add("ask", "dc-work-card");
  work.add("rates", "dc-work-card");
  const at = (): string =>
    new Date((operations.now ?? Date.now)()).toISOString();

  async function look(): Promise<void> {
    const mine = ++latest;
    try {
      const found = await operations.read();
      if (work.closed() || mine !== latest) return;
      board = found;
      trouble = null;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      trouble =
        refusal(error, { entity_required: "Choose a billing entity first." }) ??
        "No answer. This list may be out of date.";
    }
    render();
  }

  async function decide(
    change: RateChange,
    verdict: "approve" | "reject",
  ): Promise<void> {
    const reason = toCode(why);
    if (!reason) {
      work.invalid("changes", "Enter the reason for your decision.");
      return;
    }
    confirming = true;
    work.forget("changes");
    // The provider's window opens here, while the click still counts.
    const asked = operations.confirm(
      "finance.rate.decide",
      `rate/${change.change_id}`,
    );
    render();
    let proof_id: string;
    try {
      proof_id = await asked;
    } catch {
      if (work.closed()) return;
      confirming = false;
      work.invalid(
        "changes",
        "The second factor was not confirmed. Nothing was sent.",
      );
      return;
    }
    if (work.closed()) return;
    confirming = false;
    const body = { decided_at: at(), verdict, reason, proof_id };
    void work.submit("changes", async (key) => {
      await operations.decide({ change_id: change.change_id, key, body });
      why = "";
      return verdict === "approve"
        ? "Approved. Compare the affected days again under Billing."
        : "Rejected. No rate changed.";
    });
  }

  function ask(): void {
    const fresh = draft.target === "new";
    const ending = !fresh && draft.kind === "end";
    const amount = minor(draft.amount);
    if (!draft.target || !draft.from || !draft.source.trim()) {
      work.invalid(
        "ask",
        "Choose the rate, and enter the first day and the source.",
      );
      return;
    }
    if (!ending && amount === null) {
      work.invalid("ask", "Enter the price, such as 3000 or 3000.50.");
      return;
    }
    const present = board?.rates.find((r) => r.rate_id === draft.target);
    const currency = fresh
      ? draft.currency.trim().toUpperCase()
      : present?.currency;
    if (!ending && currency && !hasHundredths(currency)) {
      work.invalid("ask", `A price in ${currency} cannot be entered here.`);
      return;
    }
    if (fresh && FIELDS.some(([name]) => !draft[name].trim())) {
      work.invalid("ask", "Enter each code as it stands in the contract.");
      return;
    }
    const first = {
      requested_at: at(),
      source_ref: draft.source.trim(),
      effective_from: draft.from,
    };
    const priced: RatePrice = {
      ...first,
      amount_minor: amount ?? 0,
      effective_until: draft.until || null,
      inclusions: draft.inclusions.split(/[\s,]+/).filter(Boolean),
      // This form does not enter them, so another price keeps them.
      extras: present?.extras ?? [],
    };
    const target = draft.target;
    const line = Object.fromEntries(
      FIELDS.map(([name]) => [name, draft[name].trim()]),
    ) as Line;
    void work.submit("ask", async (key) => {
      if (fresh)
        await operations.add({
          key,
          body: {
            ...priced,
            ...line,
            disposition: draft.disposition as RateRequest["disposition"],
            currency: draft.currency.trim().toUpperCase(),
          },
        });
      else if (ending)
        await operations.end({ key, rate_id: target, body: first });
      else await operations.price({ key, rate_id: target, body: priced });
      draft.target = draft.amount = draft.from = draft.until = "";
      draft.source = draft.inclusions = "";
      return "Asked. No price changes until somebody else approves it.";
    });
  }

  function describe(change: RateChange): string {
    if (change.kind === "end") {
      // The request itself has no currency. The rate that it ends has one.
      const rate = board?.rates.find((r) => r.rate_id === change.replaces_id);
      return `No rate any more from ${change.effective_from} on.${rate ? ` Now ${money(rate.amount_minor, rate.currency)}.` : ""}`;
    }
    const price = `${money(change.amount_minor!, change.currency!)} ${days(change.effective_from, change.effective_until)}`;
    return change.kind === "add"
      ? `New: ${price}.`
      : `${price}, instead of ${money(change.present_amount_minor!, change.currency!)}.`;
  }

  function render(): void {
    if (work.closed()) return;
    const busy = work.busy("changes") || confirming;
    part("changes", [board, trouble, confirming, busy], (card) => {
      card.appendChild(el("h2", undefined, "Changes that wait"));
      card.appendChild(
        button("Look again", "look", "true", () => void look(), busy),
      );
      work.result(card, "changes");
      if (trouble) {
        const node = el("p", "dc-work-note dc-work-bad", trouble);
        node.setAttribute("role", "alert");
        card.appendChild(node);
      }
      if (confirming)
        card.appendChild(
          el(
            "p",
            "dc-work-note",
            "Confirm with your second factor in the other window.",
          ),
        );
      const open = (board?.changes ?? []).filter((c) => c.state === "open");
      if (board && !open.length)
        card.appendChild(el("p", undefined, "Nothing waits."));
      const decides = can("finance.rate.decide");
      if (decides && open.some((c) => c.requested_by !== operations.me))
        card.appendChild(
          input(
            "Reason for your decision",
            "why",
            why,
            (value) => (why = value),
            {
              disabled: busy,
              code: true,
            },
          ),
        );
      for (const change of open) {
        const row = el("div", "dc-work-item");
        mark(row, "change", change.service);
        row.appendChild(el("strong", undefined, nameOf(change)));
        row.appendChild(el("p", undefined, describe(change)));
        row.appendChild(
          el(
            "p",
            undefined,
            `${OWNERS[change.disposition]}. Source: ${change.source_ref}. ${
              change.inclusions.length
                ? `Includes ${change.inclusions.join(", ")}.`
                : ""
            }${change.extras
              .map(
                (extra) =>
                  ` Extra: ${extra.code} ${money(extra.amount_minor, change.currency!)}.`,
              )
              .join("")}`,
          ),
        );
        if (!decides || change.requested_by === operations.me)
          row.appendChild(
            el("p", undefined, "Somebody else has to approve this."),
          );
        else
          for (const [verdict, text] of [
            ["approve", "Approve"],
            ["reject", "Reject"],
          ] as const)
            row.appendChild(
              button(
                text,
                verdict,
                change.service,
                () => void decide(change, verdict),
                busy,
              ),
            );
        card.appendChild(row);
      }
      const done = (board?.changes ?? []).filter((c) => c.decision).slice(0, 5);
      if (done.length) card.appendChild(el("h3", undefined, "Decided"));
      for (const change of done) {
        const row = el(
          "p",
          "dc-work-item",
          `${change.state === "approved" ? "Approved" : "Rejected"}: ${nameOf(change)}. ${describe(change)} Reason: ${fromCode(change.decision!.reason).toLowerCase()}.`,
        );
        mark(row, "decided", `${change.service}/${change.state}`);
        card.appendChild(row);
      }
    });

    const asking = work.busy("ask");
    const live = (board?.rates ?? []).filter(
      (r) => !r.effective_until || r.effective_until > board!.today,
    );
    part("ask", [live, asking, draft.target, draft.kind], (card) => {
      card.appendChild(el("h2", undefined, "Ask for a change"));
      work.result(card, "ask");
      const field = (
        label: string,
        name: Exclude<keyof typeof draft, "target" | "kind">,
        type = "text",
      ) =>
        card.appendChild(
          input(label, name, draft[name], (value) => (draft[name] = value), {
            type,
            disabled: asking,
          }),
        );
      card.appendChild(
        choice(
          "Rate",
          "target",
          draft.target,
          [
            ["", "Choose"],
            ["new", "Something without a rate"],
            ...live.map((r): [string, string] => [
              r.rate_id,
              `${nameOf(r)}: ${money(r.amount_minor, r.currency)}`,
            ]),
          ],
          (value) => {
            draft.target = value;
            draft.inclusions =
              board?.rates
                .find((r) => r.rate_id === value)
                ?.inclusions.join(", ") ?? "";
            render();
          },
          asking,
        ),
      );
      if (draft.target === "new") {
        for (const [name, label] of FIELDS) field(label, name);
        card.appendChild(
          choice(
            "Dialyzer",
            "disposition",
            draft.disposition,
            Object.entries(OWNERS),
            (value) => (draft.disposition = value),
            asking,
          ),
        );
        field("Currency", "currency");
      } else if (draft.target)
        card.appendChild(
          choice(
            "Change",
            "kind",
            draft.kind,
            [
              ["price", "Another price"],
              ["end", "No rate any more"],
            ],
            (value) => {
              draft.kind = value;
              render();
            },
            asking,
          ),
        );
      const ending = draft.target !== "new" && draft.kind === "end";
      if (!ending) field("Price for one session", "amount");
      field(ending ? "First day without it" : "First day", "from", "date");
      if (!ending) {
        field("First day without it, if known", "until", "date");
        field("Included, as codes", "inclusions");
      }
      field("Contract page or letter", "source");
      card.appendChild(button("Ask for it", "ask", "true", ask, asking));
    });

    part("rates", board, (card) => {
      card.appendChild(el("h2", undefined, "Rates"));
      for (const line of board?.unpriced ?? []) {
        const node = el(
          "p",
          "dc-work-note dc-work-bad",
          `No rate today: ${nameOf(line)}. Such sessions stay under review.`,
        );
        mark(node, "unpriced", line.service);
        card.appendChild(node);
      }
      if (board && !board.rates.length)
        card.appendChild(el("p", undefined, "There is no rate yet."));
      const list = el("ul", "dc-work-list");
      for (const rate of board?.rates ?? []) {
        const node = el(
          "li",
          "dc-work-item",
          `${nameOf(rate)}: ${money(rate.amount_minor, rate.currency)}, ${days(rate.effective_from, rate.effective_until)}. ${OWNERS[rate.disposition]}, version ${rate.package_version}.`,
        );
        mark(node, "rate", `${rate.service}/${rate.amount_minor}`);
        list.appendChild(node);
      }
      card.appendChild(list);
    });
  }
  render();
  void look();
  return work.close;
}
