import type {
  SchemeFile,
  SchemeFiles,
  SchemeResult,
  SchemeRows,
} from "../generated/client.ts";
import { money } from "../rates/money.js";
import { createWork } from "../shell/work.js";
import { refusal } from "../shell/words.js";

export type SchemeOperations = {
  me: string;
  can: (action: string) => boolean;
  read: () => Promise<SchemeFiles>;
  open: (import_id: string) => Promise<SchemeRows>;
  send: (input: {
    key: string;
    occurred_at: string;
    body: string;
  }) => Promise<SchemeResult>;
  createIdempotencyKey?: () => string;
  now?: () => number;
};
const REASONS: Record<string, string> = {
  too_large: "It is larger than 1 MB.",
  not_a_csv_file: "It is no CSV file.",
  wrong_columns: "Its columns are not the agreed ones.",
  no_rows: "It has no row.",
  too_many_rows: "It has more than 5,000 rows.",
  wrong_scheme: "It belongs to another scheme.",
  wrong_state: "It belongs to another state.",
  wrong_entity: "It belongs to another billing entity.",
  wrong_period: "Its rows name different periods.",
  wrong_value: "A date, an amount or a name cannot be read.",
  claim_twice: "A claim is in it twice.",
};
const OUTCOMES: Record<SchemeFile["outcome"], string> = {
  imported: "Imported",
  duplicate: "Known already",
  rejected: "Not taken",
};

/** Files of a public scheme, as they came. Nothing is matched, claimed or paid. */
export function mountScheme(
  root: HTMLElement,
  operations: SchemeOperations,
): () => void {
  let found: SchemeFiles | null = null;
  let trouble: string | null = null;
  let opened: SchemeRows | null = null;
  let latest = 0;
  const work = createWork(root, {
    render,
    look,
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
    refusals: {
      not_a_scheme_officer: "Only the named scheme officer may do this.",
    },
  });
  const { el, mark, button, part } = work;
  work.add("send", "dc-work-card");
  work.add("log", "dc-work-card");
  work.add("rows", "dc-work-card");
  const time = (at: string) => new Date(at).toLocaleString();

  async function look(): Promise<void> {
    const mine = ++latest;
    try {
      const answer = await operations.read();
      if (work.closed() || mine !== latest) return;
      found = answer;
      trouble = null;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      const { code, detail } = error as {
        code?: string;
        detail?: { code?: string } | null;
      };
      trouble =
        (detail?.code ?? code) === "not_a_scheme_officer"
          ? "Only the named scheme officer sees these files."
          : (refusal(error) ?? "No answer. This list may be out of date.");
    }
    render();
  }

  async function open(import_id: string): Promise<void> {
    work.forget("log");
    try {
      const answer = await operations.open(import_id);
      if (work.closed()) return;
      opened = answer;
    } catch (error) {
      if (work.closed()) return;
      work.invalid(
        "log",
        refusal(error) ?? "No answer. The file could not be shown.",
      );
    }
    render();
  }

  function send(file: File | undefined): void {
    if (!file) return;
    const occurred_at = new Date((operations.now ?? Date.now)()).toISOString();
    void file.text().then((body) => {
      if (work.closed()) return;
      void work.submit("send", async (key) => {
        const { file: done } = await operations.send({
          key,
          occurred_at,
          body,
        });
        return `${OUTCOMES[done.outcome]}. ${explain(done)}`;
      });
    });
  }

  function explain(file: SchemeFile): string {
    if (file.outcome === "rejected")
      return `${REASONS[file.reason ?? ""] ?? "It cannot be read."}${file.line ? ` Look at line ${file.line}.` : ""}`;
    if (file.outcome === "duplicate")
      return "This is the same file as before. Nothing was added.";
    return `${file.row_count} rows for ${file.period_from} to ${file.period_to}.`;
  }

  function render(): void {
    if (work.closed()) return;
    const sending = work.busy("send");
    part("send", [found, trouble, sending], (card) => {
      card.appendChild(el("h2", undefined, "Files of the scheme"));
      card.appendChild(
        el(
          "p",
          undefined,
          "Claims, payments and appeals stay in the official portal. Here you only read what it exported.",
        ),
      );
      if (trouble) {
        const node = el("p", "dc-work-note dc-work-bad", trouble);
        node.setAttribute("role", "alert");
        card.appendChild(node);
      }
      work.result(card, "send");
      if (!found || !operations.can("finance.scheme.import")) return;
      const { source, scheme, state, entity_ref } = found.accepts;
      card.appendChild(
        el(
          "p",
          undefined,
          `Only files from ${source} for ${scheme}, ${state}, ${entity_ref}. The columns are: ${found.columns.join(",")}. Leave out names and numbers of patients.`,
        ),
      );
      const file = el("input");
      file.type = "file";
      file.accept = ".csv,text/csv";
      file.disabled = sending;
      file.setAttribute("aria-label", "File of the scheme");
      mark(file, "field-scheme");
      file.addEventListener("change", () => send(file.files?.[0]));
      card.appendChild(file);
    });
    part("log", found, (card) => {
      card.appendChild(el("h2", undefined, "What was sent"));
      card.appendChild(button("Look again", "look", "true", () => void look()));
      work.result(card, "log");
      if (found && !found.files.length)
        card.appendChild(el("p", undefined, "No file was sent yet."));
      for (const file of found?.files ?? []) {
        const row = el("div", "dc-work-item");
        mark(row, "file", `${file.outcome}/${file.reason ?? "ok"}`);
        row.appendChild(
          el(
            "strong",
            undefined,
            `${time(file.uploaded_at)}: ${OUTCOMES[file.outcome]}`,
          ),
        );
        row.appendChild(el("p", undefined, explain(file)));
        if (file.outcome !== "rejected")
          row.appendChild(
            button(
              "Show the rows",
              "open",
              file.import_id,
              () => void open(file.import_id),
            ),
          );
        card.appendChild(row);
      }
    });
    part("rows", opened, (card) => {
      if (!opened) return;
      card.appendChild(el("h2", undefined, "Rows as the source gave them"));
      for (const row of opened.rows) {
        const node = el(
          "p",
          "dc-work-item",
          `${row.claim_ref}, ${row.service_date}, ${row.package_code}, ${row.amount_minor === null ? "no amount given" : money(row.amount_minor)}: "${row.official_status}" on ${time(row.status_at)}`,
        );
        mark(node, "claim", row.claim_ref);
        card.appendChild(node);
      }
    });
  }
  render();
  void look();
  return work.close;
}
