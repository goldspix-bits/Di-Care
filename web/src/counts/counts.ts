import { localDate } from "../roster/roster.js";
import { hasHundredths } from "../shell/amount.js";
import { createWork } from "../shell/work.js";
import { fromCode, plain, refusal, toCode } from "../shell/words.js";
import { REASONS, REFUSALS, STATES, toAmount, toMinor } from "./contract.js";
import type {
  Adjustment,
  CountsOperations,
  CountView,
  LotView,
  VarianceCase,
} from "./types.ts";

const DECIDE = "stock.adjustment.decide";
type Loaded = {
  total: number;
  cases: VarianceCase[];
  requests: Adjustment[];
  corrected: Adjustment[];
  // Cases kept closing or opening while the pages were read.
  moving: boolean;
};
type Chosen = { case_id: string; count_id: string | null };
type Detail = {
  case_id: string;
  count: CountView | null;
  history: Adjustment[];
};

export function mountCounts(
  root: HTMLElement,
  operations: CountsOperations,
): () => void {
  const { can, me } = operations;
  const work = createWork(root, {
    render: () => render(),
    look: () => look(),
    refusals: REFUSALS,
    me,
    createIdempotencyKey: operations.createIdempotencyKey,
  });
  const { el, mark, button, input, choice, part, submit, invalid, result } =
    work;
  const now = operations.now ?? (() => Date.now());
  const iso = (): string => new Date(now()).toISOString();

  let listTurn = 0;
  let detailTurn = 0;
  let lotTurn = 0;
  let loaded: Loaded | null = null;
  let problem: string | null = null;
  let chosen: Chosen | null = null;
  let detail: Detail | null = null;
  let detailProblem: string | null = null;
  let confirming = false;
  let lots: LotView[] = [];
  // The case of the last count, while another one is being worked on.
  let fresh: Chosen | null = null;
  const count = {
    code: "",
    lot: "",
    observed: "",
    cost: "",
    currency: "INR",
    cause: "",
  };
  const filter = { from: "", to: "", text: "" };
  const request = { cause: "", evidence: "" };
  const decision = { reason: "" };

  type Pages = Pick<Loaded, "total" | "cases" | "moving">;
  /** Every page, from one moment as far as the totals can tell. */
  async function readCases(stopped: () => boolean): Promise<Pages | null> {
    for (let attempt = 1; ; attempt += 1) {
      const cases = new Map<string, VarianceCase>();
      const totals = new Set<number>();
      let total = 0;
      let cursor: string | null = null;
      do {
        const page = await operations.readVarianceCases({ cursor, limit: 100 });
        if (stopped()) return null;
        total = page.open_cases;
        totals.add(total);
        for (const found of page.cases) cases.set(found.case_id, found);
        cursor = page.next_cursor;
      } while (cursor);
      const moving = totals.size > 1 || cases.size !== total;
      if (!moving || attempt === 3)
        return { total, cases: [...cases.values()], moving };
    }
  }

  async function loadList(): Promise<void> {
    const turn = ++listTurn;
    const stopped = (): boolean => work.closed() || turn !== listTurn;
    const none = { adjustments: [] as Adjustment[] };
    try {
      const pages = await readCases(stopped);
      if (!pages) return;
      const [waiting, corrected] = can("stock.adjustment.read")
        ? await Promise.all([
            operations.listAdjustments({ case_id: null }),
            can("stock.adjustment.request")
              ? operations.listReversible()
              : none,
          ])
        : [none, none];
      if (stopped()) return;
      loaded = {
        ...pages,
        requests: waiting.adjustments,
        corrected: corrected.adjustments,
      };
      problem = null;
    } catch (error) {
      if (work.closed() || turn !== listTurn) return;
      loaded = null;
      problem = refusal(error, REFUSALS) ?? "No connection to the server.";
    }
    render();
  }

  async function loadDetail(): Promise<void> {
    const turn = ++detailTurn;
    const target = chosen;
    // The same case stays readable while it is read again. Another never does.
    if (detail?.case_id !== target?.case_id) detail = null;
    detailProblem = null;
    render();
    if (!target) return;
    try {
      const [view, history] = await Promise.all([
        target.count_id
          ? operations.readCount({ count_id: target.count_id })
          : null,
        can("stock.adjustment.read")
          ? operations.listAdjustments({ case_id: target.case_id })
          : { adjustments: [] },
      ]);
      if (work.closed() || turn !== detailTurn) return;
      detail = {
        case_id: target.case_id,
        count: view,
        history: history.adjustments,
      };
    } catch (error) {
      if (work.closed() || turn !== detailTurn) return;
      detail = null;
      detailProblem =
        refusal(error, REFUSALS) ?? "No connection to the server.";
    }
    render();
  }

  async function look(): Promise<void> {
    await Promise.all([loadList(), loadDetail()]);
  }

  function show(target: Chosen): void {
    chosen = target;
    fresh = null;
    Object.assign(request, { cause: "", evidence: "" });
    decision.reason = "";
    work.forget("case");
    void loadDetail();
  }

  async function findLot(): Promise<void> {
    if (work.busy("count")) return;
    const code = count.code.trim();
    const turn = ++lotTurn;
    lots = [];
    // What was entered for one lot says nothing about another.
    Object.assign(count, { lot: "", observed: "", cost: "", cause: "" });
    fresh = null;
    work.forget("count");
    render();
    if (!code) return;
    try {
      const found = await operations.findLots({ code });
      if (work.closed() || turn !== lotTurn) return;
      lots = found.lots;
      // With several lots, a person has to choose.
      if (lots.length === 1) count.lot = lots[0]!.lot_id;
      if (lots.length === 0) invalid("count", `No lot ${code} exists here.`);
      else render();
    } catch (error) {
      if (work.closed() || turn !== lotTurn) return;
      invalid(
        "count",
        refusal(error, REFUSALS) ?? "No connection to the server.",
      );
    }
  }

  function saveCount(): void {
    const lot = lots.find((found) => found.lot_id === count.lot);
    const minor = count.cost.trim() ? toMinor(count.cost) : null;
    const currency = count.currency.trim().toUpperCase();
    const cause = toCode(count.cause);
    if (!lot) return invalid("count", "Find and choose the lot first.");
    if (!/^\d{1,14}(\.\d{1,6})?$/.test(count.observed.trim()))
      return invalid("count", "Enter how much is there, such as 12 or 0.5.");
    if (count.cost.trim() && minor === null)
      return invalid("count", "Enter the cost such as 600 or 600.50.");
    if (minor !== null && !hasHundredths(currency))
      return invalid("count", `A cost in ${currency} cannot be entered here.`);
    if (count.cause.trim() && !cause)
      return invalid("count", "Write the likely cause with letters a to z.");
    const body = {
      counted_at: iso(),
      lines: [
        {
          item_id: lot.item_id,
          lot_id: lot.lot_id,
          observed: count.observed.trim(),
          unit_cost: minor === null ? null : { minor, currency },
          reported_cause: cause || null,
        },
      ],
    };
    void submit("count", async (key) => {
      const saved = await operations.recordCount({ key, body });
      const line = saved.count.lines[0]!;
      lots = [];
      Object.assign(count, {
        code: "",
        lot: "",
        observed: "",
        cost: "",
        cause: "",
      });
      if (line.case_id) {
        const target = {
          case_id: line.case_id,
          count_id: saved.count.count_id,
        };
        // Whatever is unfinished stays with the case that it was written for.
        const unfinished =
          work.busy("case") ||
          confirming ||
          [request.cause, request.evidence, decision.reason].some(Boolean);
        if (unfinished) fresh = target;
        else show(target);
        return `Saved. ${plain(line.delta)} ${line.base_unit} against the records, so a case is open.`;
      }
      return Number(line.delta) === 0
        ? "Saved. The count agrees with the records."
        : `Saved. ${plain(line.delta)} ${line.base_unit} against the records. That is too little for a case.`;
    });
  }

  function drawCount(): void {
    if (!can("stock.count")) return;
    const busy = work.busy("count");
    const deciding = work.busy("case") || confirming;
    part("count", [lots, count.lot, fresh, deciding], (card) => {
      card.appendChild(el("h2", undefined, "Count a lot"));
      result(card, "count");
      const target = fresh;
      if (target)
        card.appendChild(
          button(
            "Open the new case",
            "open-new-case",
            target.case_id,
            () => show(target),
            deciding,
          ),
        );
      const find = el("div", "dc-work-row");
      find.appendChild(
        input(
          "Lot code (scan or type)",
          "lot-code",
          count.code,
          (value) => {
            count.code = value;
          },
          { disabled: busy, changed: () => void findLot() },
        ),
      );
      find.appendChild(
        button("Find", "find-lot", "true", () => void findLot(), busy),
      );
      card.appendChild(find);
      if (lots.length === 0) return;
      card.appendChild(
        choice(
          "Lot",
          "lot",
          count.lot,
          [
            ["", "Choose the lot"],
            ...lots.map((lot): [string, string] => [
              lot.lot_id,
              `${lot.item_code}, lot ${lot.lot_code}, in ${lot.base_unit}`,
            ]),
          ],
          (value) => {
            // The figures belong to the lot for which somebody typed them.
            if (count.lot && count.lot !== value)
              Object.assign(count, { observed: "", cost: "", cause: "" });
            count.lot = value;
            render();
          },
          busy,
        ),
      );
      const row = el("div", "dc-work-row");
      for (const [text, name] of [
        ["How much is there", "observed"],
        ["Cost of one (optional)", "cost"],
        ["Currency", "currency"],
        ["Likely cause (optional)", "cause"],
      ] as const)
        row.appendChild(
          input(
            text,
            name,
            count[name],
            (value) => {
              count[name] = value;
            },
            { disabled: busy, code: name === "cause" },
          ),
        );
      card.appendChild(row);
      card.appendChild(
        button("Save count", "save-count", "true", saveCount, busy),
      );
    });
  }

  function visible(): VarianceCase[] {
    const text = filter.text.trim().toLowerCase();
    return (loaded?.cases ?? []).filter((found) => {
      const day = localDate(new Date(found.counted_at));
      return (
        (!filter.from || day >= filter.from) &&
        (!filter.to || day <= filter.to) &&
        `${found.item_code} ${found.lot_code}`.toLowerCase().includes(text)
      );
    });
  }

  const lotOf = (found: Adjustment): string =>
    `${found.item_code ?? "Item unknown"}, lot ${found.lot_code ?? found.lot_id}`;
  const amountOf = (found: Adjustment): string =>
    `${plain(found.delta)} ${found.base_unit ?? ""}`.trim();

  function drawCases(): void {
    const cases = visible();
    const waiting = new Map(
      (loaded?.requests ?? []).map((found) => [found.case_id, found]),
    );
    const open = new Set((loaded?.cases ?? []).map((found) => found.case_id));
    // A reversal waits although its case is closed.
    const closed = [...waiting.values()].filter(
      (found) => !open.has(found.case_id),
    );
    const late = cases.map((found) => Date.parse(found.due_at) < now());
    // An unanswered request belongs to its case, so the case stays open.
    const busy = work.busy("case") || confirming;
    part(
      "cases",
      [
        loaded,
        problem,
        cases,
        late,
        chosen?.case_id,
        filter.from,
        filter.to,
        filter.text,
        busy,
      ],
      (card) => {
        card.appendChild(el("h2", undefined, "Differences to look at"));
        const row = el("div", "dc-work-row");
        for (const [text, name, type] of [
          ["Counted from", "from", "date"],
          ["Counted until", "to", "date"],
          ["Item or lot", "text", "search"],
        ] as const)
          row.appendChild(
            input(
              text,
              name,
              filter[name],
              (value) => {
                filter[name] = value;
              },
              { type, changed: () => render() },
            ),
          );
        row.appendChild(
          button("Refresh", "refresh", "true", () => void look()),
        );
        card.appendChild(row);
        if (problem) {
          const node = el("p", "dc-work-note dc-work-bad", problem);
          node.setAttribute("role", "alert");
          mark(node, "list-problem");
          card.appendChild(node);
          return;
        }
        if (!loaded) {
          const node = el("p", undefined, "Loading…");
          node.setAttribute("role", "status");
          card.appendChild(node);
          return;
        }
        const total = el(
          "p",
          undefined,
          `Showing ${cases.length} of ${loaded.total} open cases.`,
        );
        mark(total, "case-count", `${cases.length}/${loaded.total}`);
        card.appendChild(total);
        if (loaded.moving) {
          const node = el(
            "p",
            "dc-work-bad-text",
            "Cases were opened or closed while this list was read. Refresh it.",
          );
          mark(node, "list-moving");
          card.appendChild(node);
        }
        const list = el("ul", "dc-work-list");
        const entry = (target: Chosen, title: string, lines: string[]) => {
          const item = el("li");
          const open = button(
            "",
            "case",
            target.case_id,
            () => show(target),
            busy,
          );
          open.className = "dc-work-choice";
          open.setAttribute(
            "aria-pressed",
            String(target.case_id === chosen?.case_id),
          );
          open.appendChild(el("strong", undefined, title));
          for (const line of lines)
            open.appendChild(el("div", undefined, line));
          item.appendChild(open);
          list.appendChild(item);
        };
        cases.forEach((found, n) =>
          entry(
            found,
            `${found.item_code}, lot ${found.lot_code}: ${plain(found.delta)} ${found.base_unit}`,
            [
              `Estimated ${toAmount(found.exposure_minor, found.currency)}. Due ${new Date(found.due_at).toLocaleString()}${late[n] ? " (overdue)" : ""}.`,
              ...found.reasons.map((reason) => `${REASONS[reason]}.`),
              ...(waiting.has(found.case_id)
                ? ["A correction waits for a decision."]
                : []),
            ],
          ),
        );
        for (const found of closed)
          entry(
            { case_id: found.case_id, count_id: found.count_id ?? null },
            `${lotOf(found)}: reversal, changes the stock by ${amountOf(found)}`,
            ["It waits for a decision."],
          );
        const text = filter.text.trim().toLowerCase();
        for (const found of loaded.corrected) {
          // After a second look at the same case, it is open or waiting again.
          if (open.has(found.case_id) || waiting.has(found.case_id)) continue;
          if (!lotOf(found).toLowerCase().includes(text)) continue;
          entry(
            { case_id: found.case_id, count_id: found.count_id ?? null },
            `Corrected: ${lotOf(found)} by ${amountOf(found)}`,
            [`Asked ${new Date(found.requested_at).toLocaleString()}.`],
          );
        }
        card.appendChild(list);
      },
    );
  }

  function ask(run: (key: string, body: Asked) => Promise<unknown>): void {
    const cause = toCode(request.cause);
    if (!cause || !request.evidence.trim()) {
      invalid("case", "Enter the cause and where the evidence is.");
      return;
    }
    const body = {
      requested_at: iso(),
      cause,
      evidence_ref: request.evidence.trim(),
    };
    void submit("case", async (key) => {
      await run(key, body);
      Object.assign(request, { cause: "", evidence: "" });
      return "Asked. Nothing changes until somebody else decides.";
    });
  }
  type Asked = { requested_at: string; cause: string; evidence_ref: string };

  async function decide(
    target: Adjustment,
    verdict: "approve" | "return" | "reject",
  ): Promise<void> {
    const reason = toCode(decision.reason);
    if (!reason) {
      invalid("case", "Enter the reason for your decision.");
      return;
    }
    confirming = true;
    work.forget("case");
    // The provider's window opens here, while the click still counts.
    const asked = operations.confirm(
      DECIDE,
      `adjustment/${target.adjustment_id}`,
    );
    render();
    let proof_id: string;
    try {
      proof_id = await asked;
    } catch {
      if (work.closed()) return;
      confirming = false;
      invalid("case", "The second factor was not confirmed. Nothing was sent.");
      return;
    }
    if (work.closed()) return;
    confirming = false;
    const body = { decided_at: iso(), verdict, reason, proof_id };
    void submit("case", async (key) => {
      await operations.decideAdjustment({
        adjustment_id: target.adjustment_id,
        key,
        body,
      });
      decision.reason = "";
      return verdict === "approve"
        ? "Approved. The stock is corrected."
        : "Decided. The stock stays as it was.";
    });
  }

  function drawCase(): void {
    const busy = work.busy("case") || confirming;
    const isOpen =
      loaded?.cases.some((found) => found.case_id === chosen?.case_id) ?? false;
    const shows = [chosen, detail, detailProblem, confirming, isOpen];
    part("case", shows, (card) => {
      card.appendChild(el("h2", undefined, "Evidence and correction"));
      result(card, "case");
      if (confirming) {
        const node = el(
          "p",
          "dc-work-note",
          "Confirm the second factor in the other window. Nothing is sent yet.",
        );
        node.setAttribute("role", "status");
        card.appendChild(node);
      }
      if (detailProblem) {
        const node = el("p", "dc-work-note dc-work-bad", detailProblem);
        node.setAttribute("role", "alert");
        mark(node, "case-problem");
        card.appendChild(node);
        return;
      }
      if (!detail) {
        card.appendChild(
          el("p", undefined, chosen ? "Loading…" : "Choose a case."),
        );
        return;
      }
      const { case_id, count: view, history } = detail;
      const evidence = el("div");
      mark(evidence, "evidence", case_id);
      card.appendChild(evidence);
      for (const line of view?.lines ?? []) {
        const item = el("div", "dc-work-item");
        const own = line.case_id === case_id;
        mark(item, "line", `${line.lot_code}/${own ? "this" : "other"}`);
        item.appendChild(
          el(
            "strong",
            undefined,
            `${line.item_code}, lot ${line.lot_code}${own ? "" : " (same count)"}`,
          ),
        );
        for (const text of [
          `Records say ${plain(line.expected)}, counted ${plain(line.observed)}, difference ${plain(line.delta)} ${line.base_unit}.`,
          `Estimated ${toAmount(line.exposure_minor, line.currency)}. It ranks the review and is not a loss.`,
          `Counted ${new Date(view!.counted_at).toLocaleString()} against ${line.movements} movements.`,
        ])
          item.appendChild(el("p", undefined, text));
        if (line.late_movements > 0) {
          const node = el(
            "p",
            "dc-work-bad-text",
            `${line.late_movements} movements from before the count arrived later. Count again.`,
          );
          mark(node, "late", String(line.late_movements));
          item.appendChild(node);
        }
        evidence.appendChild(item);
      }
      for (const found of history) {
        const item = el("div", "dc-work-item");
        mark(item, "adjustment", `${found.revision}/${found.state}`);
        item.appendChild(
          el(
            "strong",
            undefined,
            `${found.reverses_id ? "Reversal" : "Correction"} of ${amountOf(found)}${found.lot_code ? `, ${lotOf(found)}` : ""}: ${STATES[found.state]}`,
          ),
        );
        item.appendChild(
          el(
            "p",
            undefined,
            `${fromCode(found.cause)}. Evidence ${found.evidence_ref}. Asked by ${found.requested_by}.`,
          ),
        );
        if (found.decision)
          item.appendChild(
            el(
              "p",
              undefined,
              `Decision: ${fromCode(found.decision.verdict)}, ${fromCode(found.decision.reason)}.`,
            ),
          );
        evidence.appendChild(item);
      }
      const open = history.find((found) => found.state === "open");
      if (open) {
        if (can(DECIDE)) drawDecision(card, open, busy);
        return;
      }
      if (!can("stock.adjustment.request")) return;
      // A returned or rejected reversal took nothing back.
      const reversed = new Set(
        history
          .filter((found) => found.state === "posted")
          .map((found) => found.reverses_id),
      );
      const posted = history.find(
        (found) =>
          found.state === "posted" &&
          !found.reverses_id &&
          !reversed.has(found.adjustment_id),
      );
      if (!isOpen && !posted) return;
      const row = el("div", "dc-work-row");
      for (const [text, name] of [
        ["Cause", "cause"],
        ["Where the evidence is", "evidence"],
      ] as const)
        row.appendChild(
          input(
            text,
            `request-${name}`,
            request[name],
            (value) => {
              request[name] = value;
            },
            { disabled: busy, code: name === "cause" },
          ),
        );
      card.appendChild(row);
      card.appendChild(
        isOpen
          ? button(
              "Ask for the correction",
              "ask",
              "correction",
              () =>
                ask((key, body) =>
                  operations.requestAdjustment({ case_id, key, body }),
                ),
              busy,
            )
          : button(
              "Ask to reverse it",
              "ask",
              "reversal",
              () =>
                ask((key, body) =>
                  operations.requestReversal({
                    adjustment_id: posted!.adjustment_id,
                    key,
                    body,
                  }),
                ),
              busy,
            ),
      );
    });
  }

  function drawDecision(
    card: HTMLElement,
    open: Adjustment,
    busy: boolean,
  ): void {
    if (open.requested_by === me) {
      const node = el(
        "p",
        undefined,
        "You asked for this, so somebody else has to decide.",
      );
      mark(node, "own-request");
      card.appendChild(node);
      return;
    }
    card.appendChild(
      input(
        "Reason for your decision",
        "decision-reason",
        decision.reason,
        (value) => {
          decision.reason = value;
        },
        { disabled: busy, code: true },
      ),
    );
    const row = el("div", "dc-work-row");
    for (const [text, verdict] of [
      ["Approve", "approve"],
      ["Return", "return"],
      ["Reject", "reject"],
    ] as const)
      row.appendChild(
        button(text, "decide", verdict, () => void decide(open, verdict), busy),
      );
    card.appendChild(row);
    card.appendChild(
      el("p", "dc-work-small", "Each decision asks for your second factor."),
    );
  }

  function render(): void {
    if (work.closed()) return;
    drawCount();
    drawCases();
    drawCase();
  }

  if (can("stock.count")) work.add("count", "dc-work-card");
  work.add("cases", "dc-work-card");
  work.add("case", "dc-work-card");
  render();
  void loadList();
  return work.close;
}
