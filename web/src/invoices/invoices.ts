import type {
  ImportResult,
  InvoiceImport,
  InvoiceLine,
} from "../generated/client.ts";
import { money } from "../rates/money.js";
import { createWork } from "../shell/work.js";
import { COLUMNS, readLines } from "./lines.js";

export type InvoiceOperations = {
  me: string;
  send: (input: { key: string; body: InvoiceImport }) => Promise<ImportResult>;
  createIdempotencyKey?: () => string;
  now?: () => number;
};
const FIELDS = [
  ["source_booking_id", "Booking number"],
  ["service_date", "Date of the service"],
  ["line_ref", "Invoice line, such as INV-7/1"],
  ["revision", "Revision, 1 for the first"],
  ["code", "Service code"],
  ["amount", "Amount"],
  ["ownership", "FIRST, REPEAT or BYO, if it says"],
] as const;
const RESULTS: Record<string, string> = {
  matched: "agrees",
  mismatch: "differs",
  unavailable: "cannot be compared yet",
  pending: "waits for its invoice",
  overdue: "has no invoice, and it is late",
};

/** Show the invoices of the billing system to this one. Nothing is billed here. */
export function mountInvoices(
  root: HTMLElement,
  operations: InvoiceOperations,
): () => void {
  let ready: InvoiceLine[] | null = null;
  let picked = 0;
  let answer: ImportResult | null = null;
  const draft: Record<string, string> = { source: "HIMS", revision: "1" };
  const work = createWork(root, {
    render,
    look: async () => {},
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
    refusals: {
      unknown_booking:
        "A booking of this file is not known here. Import its roster first.",
      revision_conflict:
        "A line is known with other content. A correction needs a higher revision.",
      invoice_moved: "A line belongs to another session already.",
      entity_required: "Choose a place with a billing entity first.",
    },
  });
  const { el, mark, button, input, part } = work;

  /** Each currency on its own. An amount that is not there is not zero. */
  function together(lines: InvoiceLine[]): string {
    const sums = new Map<string | null, number>();
    for (const { amount_minor, currency } of lines)
      if (amount_minor !== null)
        sums.set(currency, (sums.get(currency) ?? 0) + amount_minor);
    const missing = lines.filter((line) => line.amount_minor === null).length;
    const amounts = [...sums].map(([currency, sum]) =>
      currency ? money(sum, currency) : "amounts without a currency",
    );
    return `${lines.length} lines${amounts.length ? `, together ${amounts.join(" and ")}` : ""}.${missing ? ` ${missing} without an amount.` : ""}`;
  }
  work.add("file", "dc-work-card");
  work.add("line", "dc-work-card");
  work.add("answer", "dc-work-card");

  function send(card: string, lines: InvoiceLine[]): void {
    const body = {
      occurred_at: new Date((operations.now ?? Date.now)()).toISOString(),
      lines,
    };
    void work.submit(card, async (key) => {
      answer = await operations.send({ key, body });
      ready = null;
      return `${answer.added} new, ${answer.unchanged} known already.`;
    });
  }
  function check(card: string, csv: string): InvoiceLine[] | null {
    const lines = readLines(csv);
    if (typeof lines !== "string") return lines;
    work.invalid(card, lines);
    return null;
  }

  function render(): void {
    if (work.closed()) return;
    const sending = work.busy("file");
    part("file", [ready, sending], (card) => {
      card.appendChild(el("h2", undefined, "Invoices from a file"));
      card.appendChild(
        el("p", undefined, `Export them as CSV with these columns: ${COLUMNS}`),
      );
      work.result(card, "file");
      const file = el("input");
      file.type = "file";
      file.accept = ".csv,text/csv";
      file.disabled = sending;
      file.setAttribute("aria-label", "Invoice file");
      mark(file, "field-invoices");
      file.addEventListener("change", () => {
        const chosen = file.files?.[0];
        if (!chosen) return;
        // Until this file is read, nothing of an earlier one can be sent.
        const mine = ++picked;
        ready = null;
        render();
        void chosen.text().then(
          (csv) => {
            if (work.closed() || mine !== picked) return;
            work.forget("file");
            ready = check("file", csv);
            render();
          },
          () => {
            if (work.closed() || mine !== picked) return;
            work.invalid("file", "This file cannot be read. Choose it again.");
          },
        );
      });
      card.appendChild(file);
      if (!ready) return;
      card.appendChild(el("p", undefined, together(ready)));
      const lines = ready;
      card.appendChild(
        button(
          "Compare them",
          "send-file",
          "true",
          () => send("file", lines),
          sending,
        ),
      );
    });
    const typing = work.busy("line");
    part("line", typing, (card) => {
      card.appendChild(el("h2", undefined, "One invoice line"));
      work.result(card, "line");
      for (const [name, label] of FIELDS)
        card.appendChild(
          input(
            label,
            name,
            draft[name] ?? "",
            (value) => (draft[name] = value),
            {
              type: name === "service_date" ? "date" : "text",
              disabled: typing,
            },
          ),
        );
      card.appendChild(
        button(
          "Compare it",
          "send-line",
          "true",
          () => {
            const cell = (name: string) => (draft[name] ?? "").trim();
            const row = [
              cell("source"),
              cell("line_ref"),
              cell("revision"),
              cell("source_booking_id"),
              cell("service_date"),
              cell("code"),
              cell("amount"),
              cell("amount") ? "INR" : "",
              cell("ownership"),
            ];
            const lines = check("line", `${COLUMNS}\n${row.join(",")}`);
            if (lines) send("line", lines);
          },
          typing,
        ),
      );
    });
    part("answer", answer, (card) => {
      card.appendChild(el("h2", undefined, "Result"));
      if (!answer) {
        card.appendChild(el("p", undefined, "Nothing was sent yet."));
        return;
      }
      for (const review of answer.reviews) {
        const node = el(
          "p",
          "dc-work-item",
          `${review.source_booking_id}: ${RESULTS[review.state] ?? review.state}.`,
        );
        mark(node, "compared", `${review.source_booking_id}/${review.state}`);
        card.appendChild(node);
      }
      card.appendChild(
        el(
          "p",
          undefined,
          "Look under Billing for the reasons of a difference.",
        ),
      );
    });
  }
  render();
  return work.close;
}
