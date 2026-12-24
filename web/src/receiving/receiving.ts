import type {
  AddItemRequest,
  ItemList,
  ReceiptList,
  ReceivedLine,
  ReceiveGoodsRequest,
} from "../generated/client.ts";
import { createWork } from "../shell/work.js";
import { refusal } from "../shell/words.js";

export type ReceivingOperations = {
  me: string;
  readItems: () => Promise<ItemList>;
  readReceipts: () => Promise<ReceiptList>;
  addItem: (input: { key: string; body: AddItemRequest }) => Promise<unknown>;
  receive: (input: {
    key: string;
    body: ReceiveGoodsRequest;
  }) => Promise<unknown>;
  createIdempotencyKey?: () => string;
  now?: () => number;
};

type Draft = {
  unit: string;
  quantity: string;
  lot: string;
  expiry: string;
  noExpiry: boolean;
  labels: string;
};
const emptyDraft = (): Draft => ({
  unit: "",
  quantity: "",
  lot: "",
  expiry: "",
  noExpiry: false,
  labels: "",
});
const QUANTITY = /^[0-9]{1,14}(\.[0-9]{1,6})?$/;

/** For the warehouse: goods that arrive, their lots, and the label of each unit. */
export function mountReceiving(
  root: HTMLElement,
  operations: ReceivingOperations,
): () => void {
  let items: ItemList | null = null;
  let receipts: ReceiptList | null = null;
  let trouble: string | null = null;
  let latest = 0;
  let source = "";
  let reference = "";
  let draft = emptyDraft();
  // The lines of the delivery that is being entered, with what the list shows.
  let lines: { body: ReceivedLine; text: string }[] = [];
  let item = { code: "", base: "", pack: "", factor: "" };
  const work = createWork(root, {
    render,
    look,
    refusals: {
      already_received:
        "This delivery note was entered before. Look at the list below.",
      item_exists: "This item exists already.",
      label_in_use:
        "One of these labels is already on another unit. Nothing was saved.",
      label_count_differs: "Scan one label for each single unit.",
      lot_expiry_differs:
        "This lot is known with another expiry date. Check the package. Nothing was saved.",
      quantity_not_exact: "This quantity cannot be converted exactly.",
      unknown_unit: "This item or unit is not known here. Look again.",
    },
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
  });
  const { el, mark, button, part } = work;
  const put = (parent: HTMLElement, ...nodes: HTMLElement[]) =>
    nodes.forEach((node) => parent.appendChild(node));
  for (const name of ["delivery", "item", "receipts"])
    work.add(name, "dc-work-card");
  const at = () => new Date((operations.now ?? Date.now)()).toISOString();

  async function look(): Promise<void> {
    const mine = ++latest;
    try {
      const found = await Promise.all([
        operations.readItems(),
        operations.readReceipts(),
      ]);
      if (work.closed() || mine !== latest) return;
      [items, receipts] = found;
      trouble = null;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      trouble = refusal(error) ?? "No answer. This list may be out of date.";
    }
    render();
  }

  // Every unit of every item. The choice names both.
  const units = () =>
    (items?.items ?? []).flatMap((i) =>
      i.units.map((unit) => ({ item: i, unit, id: unit.conversion_id })),
    );

  function addLine(): void {
    const chosen = units().find((u) => u.id === draft.unit);
    const quantity = draft.quantity.trim();
    const lot = draft.lot.trim();
    const serials = draft.labels
      .split(/\s+/)
      .filter(Boolean)
      .map((label) => label.toUpperCase());
    const held = lines.flatMap((line) => line.body.serials ?? []);
    const wrong = !chosen
      ? "Choose the item."
      : !QUANTITY.test(quantity) || !/[1-9]/.test(quantity)
        ? "Enter the quantity as a number above zero."
        : !lot
          ? "Enter the lot code."
          : !draft.expiry && !draft.noExpiry
            ? "Enter the expiry date, or say that the package shows none."
            : new Set([...held, ...serials]).size !==
                held.length + serials.length
              ? "A label was scanned twice."
              : null;
    if (wrong || !chosen) {
      work.invalid("delivery", wrong ?? "Choose the item.");
      return;
    }
    const expiry = draft.noExpiry ? null : draft.expiry;
    lines.push({
      body: {
        item_id: chosen.item.item_id,
        conversion_id: chosen.id,
        quantity,
        lot_code: lot,
        expiry,
        serials,
      },
      text: `${quantity} ${chosen.unit.name} ${chosen.item.code}, lot ${lot}, ${expiry ? `expires ${expiry}` : "no expiry shown"}, ${serials.length} labels`,
    });
    draft = emptyDraft();
    render();
  }

  function save(): void {
    const from = source.trim();
    const ref = reference.trim();
    if (!from || !ref || !lines.length) {
      work.invalid(
        "delivery",
        "Enter the supplier, the delivery note and at least one line.",
      );
      return;
    }
    const body: ReceiveGoodsRequest = {
      received_at: at(),
      source: from,
      external_ref: ref,
      lines: lines.map((line) => line.body),
    };
    void work.submit("delivery", async (key) => {
      await operations.receive({ key, body });
      lines = [];
      source = reference = "";
      return `Delivery ${ref} is saved. Its stock can be used now.`;
    });
  }

  function saveItem(): void {
    const [code, base, pack, factor] = [
      item.code,
      item.base,
      item.pack,
      item.factor,
    ].map((value) => value.trim()) as [string, string, string, string];
    if (!code || !base || Boolean(pack) !== Boolean(factor)) {
      work.invalid(
        "item",
        "Enter the code and the single unit. A pack needs its name and its content.",
      );
      return;
    }
    if (factor && (!QUANTITY.test(factor) || !/[1-9]/.test(factor))) {
      work.invalid("item", "Enter the content of a pack as a number.");
      return;
    }
    const body: AddItemRequest = {
      added_at: at(),
      code,
      base_unit: base,
      packs: pack ? [{ name: pack, factor }] : [],
    };
    void work.submit("item", async (key) => {
      await operations.addItem({ key, body });
      item = { code: "", base: "", pack: "", factor: "" };
      return `Item ${code} is saved.`;
    });
  }

  function render(): void {
    if (work.closed()) return;
    const busy = work.busy("delivery");
    part("delivery", [items, trouble, lines, draft.noExpiry, busy], (card) => {
      card.appendChild(el("h2", undefined, "New delivery"));
      if (trouble) {
        const node = el("p", "dc-work-note dc-work-bad", trouble);
        node.setAttribute("role", "alert");
        mark(node, "trouble");
        card.appendChild(node);
      }
      card.appendChild(
        button("Look again", "look", "true", () => void look(), busy),
      );
      work.result(card, "delivery");
      if (!items) return;
      const disabled = { disabled: busy };
      put(
        card,
        work.input(
          "Supplier",
          "source",
          source,
          (value) => (source = value),
          disabled,
        ),
        work.input(
          "Delivery note number",
          "reference",
          reference,
          (value) => (reference = value),
          disabled,
        ),
      );
      lines.forEach((line, n) => {
        const row = el("div", "dc-work-item");
        mark(row, "line", String(n + 1));
        put(
          row,
          el("p", undefined, line.text),
          button(
            "Remove",
            "remove",
            String(n + 1),
            () => {
              lines = lines.filter((other) => other !== line);
              render();
            },
            busy,
          ),
        );
        card.appendChild(row);
      });
      put(
        card,
        work.choice(
          "Item and unit",
          "unit",
          draft.unit,
          [
            ["", "Choose"],
            ...units().map(({ id, item: i, unit }): [string, string] => [
              id,
              `${i.code}, ${unit.name}${unit.name === i.base_unit ? "" : ` of ${unit.factor} ${i.base_unit}`}`,
            ]),
          ],
          (value) => (draft.unit = value),
          busy,
        ),
        work.input(
          "Quantity",
          "quantity",
          draft.quantity,
          (value) => (draft.quantity = value),
          disabled,
        ),
        work.input(
          "Lot code",
          "lot",
          draft.lot,
          (value) => (draft.lot = value),
          disabled,
        ),
      );
      if (!draft.noExpiry)
        card.appendChild(
          work.input(
            "Expiry date",
            "expiry",
            draft.expiry,
            (value) => (draft.expiry = value),
            { type: "date", disabled: busy },
          ),
        );
      put(
        card,
        button(
          draft.noExpiry
            ? "Enter an expiry date"
            : "The package shows no expiry date",
          "no-expiry",
          String(draft.noExpiry),
          () => {
            draft.noExpiry = !draft.noExpiry;
            render();
          },
          busy,
        ),
        work.input(
          "Labels, for units that are scanned one by one",
          "labels",
          draft.labels,
          (value) => (draft.labels = value),
          disabled,
        ),
        el(
          "p",
          undefined,
          "Put one label on each dialyzer, then scan it with a space in between. Each labelled unit is for one use only.",
        ),
        button("Add this line", "add-line", "true", addLine, busy),
        button("Save the delivery", "save-delivery", "true", save, busy),
      );
    });

    const adding = work.busy("item");
    part("item", [adding], (card) => {
      const disabled = { disabled: adding };
      card.appendChild(el("h2", undefined, "New item"));
      work.result(card, "item");
      put(
        card,
        work.input(
          "Item code",
          "item-code",
          item.code,
          (value) => (item.code = value),
          disabled,
        ),
        work.input(
          "Single unit, for example each",
          "item-base",
          item.base,
          (value) => (item.base = value),
          disabled,
        ),
        work.input(
          "Pack, for example carton (optional)",
          "item-pack",
          item.pack,
          (value) => (item.pack = value),
          disabled,
        ),
        work.input(
          "Single units in one pack",
          "item-factor",
          item.factor,
          (value) => (item.factor = value),
          disabled,
        ),
        button("Save the item", "save-item", "true", saveItem, adding),
      );
    });

    part("receipts", receipts, (card) => {
      if (!receipts) return;
      card.appendChild(el("h2", undefined, "Latest deliveries"));
      if (!receipts.receipts.length)
        card.appendChild(el("p", undefined, "None yet."));
      for (const receipt of receipts.receipts) {
        const row = el("div", "dc-work-item");
        mark(row, "receipt", receipt.external_ref);
        row.appendChild(
          el(
            "strong",
            undefined,
            `${receipt.source}, ${receipt.external_ref}, ${new Date(receipt.recorded_at).toLocaleString()}`,
          ),
        );
        for (const line of receipt.lines)
          row.appendChild(
            el(
              "p",
              undefined,
              `${line.quantity} ${line.unit} ${line.item_code}${line.unit === line.base_unit ? "" : ` (${line.base_quantity} ${line.base_unit})`}, lot ${line.lot_code}, ${line.expiry ? `expires ${line.expiry}` : "no expiry shown"}, ${line.labels} labels`,
            ),
          );
        card.appendChild(row);
      }
      if (receipts.more)
        card.appendChild(
          el("p", undefined, "There are older deliveries that are not shown."),
        );
    });
  }

  render();
  void look();
  return work.close;
}
