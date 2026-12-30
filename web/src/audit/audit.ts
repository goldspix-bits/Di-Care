import type { AuditPage, AuditRow } from "../generated/client.ts";
import { createWork } from "../shell/work.js";
import { fromCode, refusal } from "../shell/words.js";

export type AuditQuery = {
  since?: string;
  until?: string;
  person?: string;
  object_ref?: string;
  patient?: string;
  refused_only?: boolean;
  before?: string;
};
export type AuditOperations = {
  search: (asked: AuditQuery) => Promise<AuditPage>;
};

const ID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const REFUSALS = {
  invalid_period: "Choose a start before the end, at most 92 days apart.",
};

/** "readSession" and "session.started" become "Read session", "Session started". */
export function named(operation: string): string {
  if (operation === "unknown") return "Something that was refused";
  return fromCode(
    operation
      .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
      .replace(/\./g, "_")
      .toLowerCase(),
  );
}

/** For an auditor: who looked at or changed what, the newest first. */
export function mountAudit(
  root: HTMLElement,
  operations: AuditOperations,
): () => void {
  let since = "";
  let until = "";
  let person = "";
  let record = "";
  let patient = "";
  let refusedOnly = false;
  let rows: AuditRow[] = [];
  let shown: { asked: AuditQuery; page: AuditPage } | null = null;
  let trouble: string | null = null;
  let waiting = false;
  let latest = 0;
  const work = createWork(root, {
    render,
    look: async () => {},
    refusals: REFUSALS,
    me: "",
  });
  const { el, mark, button, part } = work;
  for (const name of ["search", "rows"]) work.add(name, "dc-work-card");

  async function find(asked: AuditQuery, more: boolean): Promise<void> {
    const mine = ++latest;
    waiting = true;
    trouble = null;
    // An old list must not look like the answer to a new question.
    if (!more) {
      rows = [];
      shown = null;
    }
    render();
    try {
      const page = await operations.search(asked);
      if (work.closed() || mine !== latest) return;
      rows = [...rows, ...page.rows];
      // The next page needs the same period, also if it was left open.
      const { since, until } = page;
      shown = { asked: { ...asked, since, until }, page };
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      trouble =
        refusal(error, REFUSALS) ?? "No answer. Nothing is known. Try again.";
    }
    waiting = false;
    render();
  }

  function ask(): void {
    const who = person.trim();
    const whose = patient.trim();
    if ((who && !ID.test(who)) || (whose && !ID.test(whose))) {
      latest++;
      waiting = false;
      rows = [];
      shown = null;
      trouble = "A person or patient is given by the full identifier.";
      render();
      return;
    }
    const asked: AuditQuery = {};
    const from = work.moment(since);
    const to = work.moment(until);
    if ((since && !from) || (until && !to) || work.half("search")) {
      latest++;
      waiting = false;
      rows = [];
      shown = null;
      trouble = "One of the times is not clear. See the note beside it.";
      render();
      work.excuse("search");
      return;
    }
    if (from) asked.since = from;
    if (to) asked.until = to;
    if (who) asked.person = who;
    if (whose) asked.patient = whose;
    if (record.trim()) asked.object_ref = record.trim();
    if (refusedOnly) asked.refused_only = true;
    void find(asked, false);
  }

  function render(): void {
    if (work.closed()) return;
    part("search", [trouble, waiting, refusedOnly], (card) => {
      card.appendChild(el("h2", undefined, "Who read or did what"));
      const time = { type: "datetime-local" };
      for (const field of [
        work.input("From", "since", since, (v) => (since = v), time),
        work.input("To", "until", until, (v) => (until = v), time),
        work.input("Person ID", "person", person, (v) => (person = v)),
        work.input(
          "Session ID, serial or other record",
          "record",
          record,
          (v) => (record = v),
        ),
        work.input("Patient ID", "patient", patient, (v) => (patient = v)),
        button(
          refusedOnly ? "Show everything" : "Show refused attempts only",
          "refused-only",
          String(refusedOnly),
          () => {
            refusedOnly = !refusedOnly;
            render();
          },
        ),
        button("Search", "search", "true", ask, waiting),
        el(
          "p",
          undefined,
          "Without dates, this looks at the last seven days. A patient search finds the pages of one session or dialyzer, not lists that name several patients. Your search is recorded too.",
        ),
      ])
        card.appendChild(field);
      if (trouble) {
        const node = el("p", "dc-work-note dc-work-bad", trouble);
        node.setAttribute("role", "alert");
        mark(node, "trouble");
        card.appendChild(node);
      }
    });

    part("rows", [rows, shown, waiting], (card) => {
      if (!shown) return;
      const { asked, page } = shown;
      const clock = (value: string) => new Date(value).toLocaleString();
      card.appendChild(
        el(
          "h2",
          undefined,
          `${rows.length}${page.next ? " or more" : ""} from ${clock(page.since)} to ${clock(page.until)}`,
        ),
      );
      for (const row of rows) {
        const item = el("div", "dc-work-item");
        mark(item, "row", `${row.operation}/${row.decision}`);
        item.appendChild(
          el(
            "strong",
            row.decision === "denied" ? "dc-work-bad-text" : undefined,
            `${clock(row.recorded_at)}: ${named(row.operation)}${row.decision === "denied" ? ", refused" : ""}`,
          ),
        );
        item.appendChild(el("p", undefined, `Person ${row.person}`));
        if (row.object_ref)
          item.appendChild(el("p", undefined, `Record ${row.object_ref}`));
        card.appendChild(item);
      }
      const { next } = page;
      if (next)
        card.appendChild(
          button(
            "Show older",
            "older",
            "true",
            () => void find({ ...asked, before: next }, true),
            waiting,
          ),
        );
    });
  }

  render();
  ask();
  return work.close;
}
