import type { ItemList, ReceivedLine } from "../generated/client.ts";
import type { createWork } from "../shell/work.ts";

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
export const QUANTITY = /^[0-9]{1,14}(\.[0-9]{1,6})?$/;
export const lineRefusals: Record<string, string> = {
  label_in_use:
    "One of these labels is already on another unit. Nothing was saved.",
  label_count_differs: "Scan one label for each single unit.",
  lot_expiry_differs:
    "This lot is known with another expiry date. Check the package. Nothing was saved.",
  quantity_not_exact: "This quantity cannot be converted exactly.",
  unknown_unit: "This item or unit is not known here. Look again.",
};

/** Lines of goods that are entered one by one: item, lot, expiry and labels. */
export function createLines(
  work: ReturnType<typeof createWork>,
  name: string,
  known: () => ItemList | null,
  render: () => void,
) {
  const { el, mark, button } = work;
  const put = (parent: HTMLElement, ...nodes: HTMLElement[]) =>
    nodes.forEach((node) => parent.appendChild(node));
  let draft = emptyDraft();
  // What will be sent, with what the list shows.
  let lines: { body: ReceivedLine; text: string }[] = [];

  // Every unit of every item. The choice names both.
  const units = () =>
    (known()?.items ?? []).flatMap((i) =>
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
      work.invalid(name, wrong ?? "Choose the item.");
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

  function draw(card: HTMLElement, busy: boolean): void {
    const disabled = { disabled: busy };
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
    );
  }

  return {
    draw,
    lines: () => lines.map((line) => line.body),
    /** Goods that were typed and not added would be lost with the save. */
    left: (): boolean => {
      const { quantity, lot, expiry, labels } = draft;
      if (![quantity, lot, expiry, labels].some((text) => text.trim()))
        return false;
      work.invalid(
        name,
        "The last line was not added. Add it, or empty its fields.",
      );
      return true;
    },
    // Changes whenever the form has to be drawn again.
    shown: () => [lines, draft.noExpiry],
    clear: () => {
      lines = [];
      draft = emptyDraft();
    },
  };
}
