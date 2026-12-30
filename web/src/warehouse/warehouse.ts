import type {
  Availability,
  LabelView,
  ReprintRequest,
  SupplierReturnRequest,
  SupplierReturns,
} from "../generated/client.ts";
import { QUANTITY } from "../receiving/lines.js";
import { createWork } from "../shell/work.js";
import { fromCode, refusal, toCode } from "../shell/words.js";
import { barcode } from "./barcode.js";

export type WarehouseOperations = {
  me: string;
  readStock: () => Promise<Availability>;
  readReturns: () => Promise<SupplierReturns>;
  readLabel: (input: { serial: string }) => Promise<LabelView>;
  reprint: (input: {
    serial: string;
    key: string;
    body: ReprintRequest;
  }) => Promise<{ label: LabelView }>;
  returnGoods: (input: {
    key: string;
    body: SupplierReturnRequest;
  }) => Promise<unknown>;
  print: () => void;
  createIdempotencyKey?: () => string;
  now?: () => number;
};

const SERIAL = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;
// Bars are borders, because browsers leave backgrounds out when they print.
const STYLES = `
.dc-label { display: inline-block; padding: 4mm; background: #fff; color: #000; border: 1px dashed #526375; }
.dc-label-bars { display: flex; height: 14mm; padding: 0 3.3mm; }
.dc-label-bars i { display: block; border: 0 solid #000; }
.dc-label p { margin: 1mm 0 0; font: 3mm sans-serif; }
@media print {
  body * { visibility: hidden; }
  .dc-label, .dc-label * { visibility: visible; }
  .dc-label { position: fixed; left: 0; top: 0; border: 0; }
}
`;
const MODULE = 0.33;
const STATES: Record<LabelView["state"], string> = {
  AVAILABLE: "Can be used",
  UNTESTED: "Used, waits for its test",
  HELD: "On hold",
  EXHAUSTED: "Used up",
  DISCARDED: "Discarded",
  RETURNED: "Returned to the supplier",
};
const emptyReturn = () => ({
  supplier: "",
  note: "",
  lot: "",
  quantity: "",
  labels: "",
  reason: "",
});

/** For the warehouse: a new label for a damaged one, and goods that go back. */
export function mountWarehouse(
  root: HTMLElement,
  operations: WarehouseOperations,
): () => void {
  let stock: Availability | null = null;
  let returns: SupplierReturns | null = null;
  let trouble: string | null = null;
  let latest = 0;
  let serial = "";
  let label: LabelView | null = null;
  let why = "";
  let searching = false;
  let unknown: string | null = null;
  // A label may be printed only after its reprint is saved.
  let ready = false;
  let draft = emptyReturn();
  const work = createWork(root, {
    render,
    look,
    refusals: {
      already_returned: "This lot is on this return note already.",
      insufficient_stock:
        "There is not that much left, or some of it is reserved.",
      label_ended:
        "This unit was used up, discarded or returned. It gets no new label.",
      label_on_other_lot: "One of these labels belongs to another lot.",
      labelled_stock:
        "These units have labels. Scan the label of each unit that goes back.",
      unit_not_returnable:
        "Only units that were never used can go back. Look at each label.",
      unknown_label: "One of these labels is not known here.",
    },
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
  });
  const { el, mark, button, part } = work;
  for (const name of ["label", "return", "returns"])
    work.add(name, "dc-work-card");
  root.appendChild(el("style", undefined, STYLES));
  const at = () => new Date((operations.now ?? Date.now)()).toISOString();

  async function look(): Promise<void> {
    const mine = ++latest;
    try {
      const found = await Promise.all([
        operations.readStock(),
        operations.readReturns(),
      ]);
      if (work.closed() || mine !== latest) return;
      [stock, returns] = found;
      trouble = null;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      trouble = refusal(error) ?? "No answer. This list may be out of date.";
    }
    render();
  }

  async function find(): Promise<void> {
    const wanted = serial.trim();
    if (searching || work.busy("label")) return;
    label = null;
    ready = false;
    unknown = null;
    if (!SERIAL.test(wanted)) {
      unknown = "Scan the label, or type its number.";
      render();
      return;
    }
    searching = true;
    render();
    try {
      const found = await operations.readLabel({ serial: wanted });
      if (work.closed()) return;
      label = found;
    } catch (error) {
      if (work.closed()) return;
      unknown =
        refusal(error, { not_found: "This label is not known here." }) ??
        "No answer. Try again.";
    }
    searching = false;
    render();
  }

  function reprint(): void {
    const reason = toCode(why);
    if (!label || !reason) {
      work.invalid("label", "Say why this unit needs a new label.");
      return;
    }
    const unit = label.serial;
    const body: ReprintRequest = { printed_at: at(), reason };
    void work.submit("label", async (key) => {
      const done = await operations.reprint({ serial: unit, key, body });
      label = done.label;
      why = "";
      ready = true;
      return `The new label for ${unit} is saved. Print it, put it on this unit and destroy the old one.`;
    });
  }

  function sendBack(): void {
    const supplier = draft.supplier.trim();
    const external_ref = draft.note.trim();
    const quantity = draft.quantity.trim();
    const serials = draft.labels
      .split(/[\s,;]+/)
      .filter(Boolean)
      .map((value) => value.toUpperCase());
    const reason = toCode(draft.reason);
    if (
      !supplier ||
      !external_ref ||
      !draft.lot ||
      !reason ||
      Boolean(quantity) === Boolean(serials.length) ||
      (quantity && (!QUANTITY.test(quantity) || !/[1-9]/.test(quantity))) ||
      serials.some((value) => !SERIAL.test(value)) ||
      new Set(serials).size !== serials.length
    ) {
      work.invalid(
        "return",
        "Enter the supplier, the return note, the lot, the reason, and either a quantity or each label once.",
      );
      return;
    }
    const body: SupplierReturnRequest = {
      returned_at: at(),
      supplier,
      external_ref,
      lot_id: draft.lot,
      quantity: quantity || null,
      serials,
      reason,
    };
    void work.submit("return", async (key) => {
      await operations.returnGoods({ key, body });
      draft = emptyReturn();
      return `Return ${external_ref} is saved. Its goods are out of stock now.`;
    });
  }

  function drawLabel(card: HTMLElement, unit: LabelView): void {
    const sheet = el("div", "dc-label");
    mark(sheet, "print-label", unit.serial);
    const bars = el("div", "dc-label-bars");
    barcode(unit.serial).forEach((width, n) => {
      const bar = el("i");
      const size = `${(width * MODULE).toFixed(2)}mm`;
      if (n % 2) bar.style.width = size;
      else bar.style.borderLeftWidth = size;
      bars.appendChild(bar);
    });
    sheet.appendChild(bars);
    sheet.appendChild(el("p", undefined, unit.serial));
    sheet.appendChild(
      el(
        "p",
        undefined,
        `${unit.item_code} · ${unit.lot_code} · ${unit.expiry ?? "no expiry shown"}`,
      ),
    );
    card.appendChild(sheet);
  }

  function render(): void {
    if (work.closed()) return;
    const printing = work.busy("label");
    part("label", [label, unknown, searching, ready, printing], (card) => {
      card.appendChild(el("h2", undefined, "Print a label again"));
      const field = work.input(
        "Scan or type the label",
        "label-serial",
        serial,
        (value) => (serial = value),
        { disabled: printing || searching, changed: () => void find() },
      );
      card.appendChild(field);
      card.appendChild(
        button("Look up", "find-label", "true", () => void find(), printing),
      );
      if (unknown) {
        const node = el("p", "dc-work-note dc-work-bad", unknown);
        node.setAttribute("role", "alert");
        mark(node, "label-unknown");
        card.appendChild(node);
      }
      work.result(card, "label");
      if (!label) return;
      const about = el("div", "dc-work-item");
      mark(about, "label-found", label.serial);
      for (const text of [
        `${label.serial}: ${label.sent_away ? "Sent to another place" : STATES[label.state]}`,
        `${label.item_code}, lot ${label.lot_code}, ${label.expiry ? `expires ${label.expiry}` : "no expiry shown"}`,
        `Came with ${label.source}, ${label.external_ref}. Labelled ${new Date(label.labelled_at).toLocaleString()}.`,
        label.reprint_count
          ? `Printed again ${label.reprint_count} times:`
          : "Never printed again.",
        ...label.reprints.map(
          (print) =>
            `${new Date(print.printed_at).toLocaleString()}: ${fromCode(print.reason)}`,
        ),
      ])
        about.appendChild(el("p", undefined, text));
      card.appendChild(about);
      if (ready) {
        drawLabel(card, label);
        card.appendChild(
          button("Print this label", "print", "true", operations.print),
        );
        return;
      }
      if (!["AVAILABLE", "UNTESTED", "HELD"].includes(label.state)) return;
      card.appendChild(
        work.input(
          "Why it needs a new label",
          "label-reason",
          why,
          (value) => (why = value),
          { disabled: printing, code: true },
        ),
      );
      card.appendChild(
        button("Make a new label", "reprint", "true", reprint, printing),
      );
    });

    const busy = work.busy("return");
    part("return", [stock, trouble, busy], (card) => {
      card.appendChild(el("h2", undefined, "Send goods back"));
      if (trouble) {
        const node = el("p", "dc-work-note dc-work-bad", trouble);
        node.setAttribute("role", "alert");
        mark(node, "trouble");
        card.appendChild(node);
      }
      card.appendChild(
        button("Look again", "look", "true", () => void look(), busy),
      );
      work.result(card, "return");
      if (!stock) return;
      const lots: [string, string][] = stock.items.flatMap((item) =>
        item.lots
          .filter((lot) => Number(lot.on_hand) > 0)
          .map((lot): [string, string] => [
            lot.lot_id,
            `${item.code}, lot ${lot.lot_code}, ${lot.on_hand} ${item.base_unit}${lot.status === "usable" ? "" : ` (${lot.status})`}`,
          ]),
      );
      const text = (
        shown: string,
        name: string,
        key: Exclude<keyof typeof draft, "lot">,
      ) =>
        card.appendChild(
          work.input(shown, name, draft[key], (value) => (draft[key] = value), {
            disabled: busy,
            code: key === "reason",
          }),
        );
      text("Supplier", "return-supplier", "supplier");
      text("Return note number", "return-note", "note");
      card.appendChild(
        work.choice(
          "Lot",
          "return-lot",
          draft.lot,
          [["", "Choose the lot"], ...lots],
          (value) => (draft.lot = value),
          busy,
        ),
      );
      text("Quantity, for goods without labels", "return-quantity", "quantity");
      text("Or the label of each unit", "return-labels", "labels");
      text("Reason", "return-reason", "reason");
      card.appendChild(
        button("Save the return", "save-return", "true", sendBack, busy),
      );
    });

    part("returns", returns, (card) => {
      if (!returns) return;
      card.appendChild(el("h2", undefined, "Latest returns"));
      if (!returns.returns.length)
        card.appendChild(el("p", undefined, "None yet."));
      for (const sent of returns.returns) {
        const row = el("div", "dc-work-item");
        mark(row, "returned", sent.external_ref);
        row.appendChild(
          el(
            "strong",
            undefined,
            `${sent.supplier}, ${sent.external_ref}, ${new Date(sent.returned_at).toLocaleString()}`,
          ),
        );
        row.appendChild(
          el(
            "p",
            undefined,
            `${sent.quantity} ${sent.base_unit} ${sent.item_code}, lot ${sent.lot_code}: ${fromCode(sent.reason)}${sent.serials.length ? `. ${sent.serials.join(", ")}` : ""}`,
          ),
        );
        card.appendChild(row);
      }
      if (returns.more)
        card.appendChild(
          el("p", undefined, "There are older returns that are not shown."),
        );
    });
  }

  render();
  void look();
  return work.close;
}
