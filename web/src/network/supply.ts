// Stock and machines: what runs out, what expires, who used a lot, and repairs.
import type {
  ExpiringLot,
  LotSearch,
  SupplyItem,
} from "../generated/client.ts";
import { refusal } from "../shell/words.js";
import { everyone, money, partly } from "./figures.js";
import {
  figure,
  lastFull,
  library,
  shown,
  type Both,
  type Kpi,
  type Place,
} from "./library.js";
import {
  countedCard,
  listed,
  missingCard,
  mountPage,
  pickOne,
  trendCard,
  type Card,
  type Page,
  type PageOperations,
} from "./page.js";
import { drawTable } from "./panels.js";

const number = (value: number, most = 0): string =>
  value.toLocaleString(undefined, { maximumFractionDigits: most });
const date = (day: string): string =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });

/** Days of care that the usable stock lasts, at the pace of the last four weeks. */
export function lasts(item: SupplyItem): number | null {
  const used = Number(item.used);
  return item.usable == null || !used || !item.care_days
    ? null
    : Number(item.usable) / (used / item.care_days);
}

const stockText = (item: SupplyItem | undefined): string | null => {
  if (item?.usable == null) return null;
  const days = lasts(item);
  return `${number(Number(item.usable), 1)}${days === null ? "" : ` · ${number(Math.floor(days))} days`}`;
};

/** Every item, with a column for each of these centres. */
export function drawStock(page: Page, card: HTMLElement, places: Place[]) {
  const { el } = page.work;
  const items = new Map(
    places.flatMap((one) =>
      one.supply.items.map((item) => [`${item.code}/${item.base_unit}`, item]),
    ),
  );
  if (!items.size) {
    card.appendChild(
      el("p", undefined, partly(page.missing, "No item is recorded.")),
    );
    return;
  }
  drawTable(
    page.work,
    card,
    "Usable stock",
    ["Item", ...places.map((one) => one.name)],
    [...items].map(([code, first]) => {
      const each = places.map((one) =>
        one.supply.items.find((i) => `${i.code}/${i.base_unit}` === code),
      );
      const days = each.map((one) => (one ? lasts(one) : null));
      const known = days.filter((one): one is number => one !== null);
      const kits = places.filter((_, n) => each[n]?.essential);
      const where =
        kits.length === each.filter(Boolean).length
          ? ""
          : ` at ${listed(kits.map((one) => one.name))}`;
      const least = Math.min(...known);
      return {
        code,
        label: `${first.code}, ${first.base_unit}${kits.length ? ` (in every kit${where})` : ""}`,
        cells: each.map((one, n) => ({
          text: one ? stockText(one) : "Not kept",
          low:
            known.length > 1 && days[n] === least && least < Math.max(...known),
        })),
      };
    }),
  );
  card.appendChild(
    el(
      "p",
      "dc-work-small",
      `What can be used now, and the days of care it lasts at the pace of the last four weeks.${places.length > 1 ? " ▼ marks the centre where it ends first." : ""} Unknown means that a count found another amount, or that a delivery has no expiry date.`,
    ),
  );
}

const DAY = 86_400_000;
const left = (lot: { expiry: string }, today: string): number =>
  Math.round((Date.parse(lot.expiry) - Date.parse(today)) / DAY);
const SPANS: [string, string, (days: number) => boolean][] = [
  ["expired", "Already expired", (days) => days < 0],
  ["to_30", "Within 30 days", (days) => days >= 0 && days <= 30],
  ["to_90", "In 31 to 90 days", (days) => days > 30],
];
/** Such as "₹4,000 · 30 each". Amounts of different units are only counted as lots. */
export function worth(lots: ExpiringLot[]): string {
  if (!lots.length) return "0";
  const sums = new Map<string, number>();
  for (const { value_minor, currency } of lots)
    if (value_minor != null && currency)
      sums.set(currency, (sums.get(currency) ?? 0) + value_minor);
  const without = lots.filter((one) => one.value_minor == null).length;
  return [
    ...[...sums].map(([currency, sum]) => money(sum, currency)),
    `${number(lots.length)} ${lots.length === 1 ? "lot" : "lots"}`,
    ...(without && sums.size ? [`${number(without)} without a cost`] : []),
  ].join(" · ");
}

/** A hold is still stock that expires. It is not stock that can move. */
function heldLine(lots: ExpiringLot[]): string {
  const held = lots.filter((lot) => lot.on_hold).length;
  if (!held) return "";
  return held === 1
    ? "1 lot is on hold and cannot move, and it expires within 90 days or already did."
    : `${number(held)} lots are on hold and cannot move, and they expire within 90 days or already did.`;
}

/** Nobody may read "nothing expires" while a lot is on hold or its amount is not known. */
function expiresSoon(places: Place[]): string {
  const lots = places.flatMap((one) => one.supply.expiring);
  const free = lots.filter((lot) => !lot.on_hold);
  const unsure = places.filter((one) => one.supply.expiring_unknown?.length);
  const count = unsure.reduce(
    (sum, one) => sum + (one.supply.expiring_unknown?.length ?? 0),
    0,
  );
  const hold = heldLine(lots);
  const known = free.length
    ? `Stock that expires within 90 days, or already did: ${worth(free)}.`
    : count && !hold
      ? "No lot with a known amount and date expires within 90 days."
      : hold || "Nothing in stock expires within 90 days.";
  const more = count
    ? ` There ${count === 1 ? "is 1 lot" : `are ${number(count)} lots`} whose amount or date is not known (${listed(unsure.map((one) => one.name))}), so more can expire.`
    : "";
  return `${known}${free.length && hold ? ` ${hold}` : ""}${more}`;
}

const FIRST = 8;
export function drawExpiring(page: Page, card: HTMLElement, places: Place[]) {
  const { el, mark, button } = page.work;
  const lots = places
    .flatMap((place) =>
      place.supply.expiring.map((lot) => ({
        place,
        lot,
        days: left(lot, place.supply.today),
      })),
    )
    .sort((a, b) => a.days - b.days);
  const unsure = places.flatMap((place) =>
    (place.supply.expiring_unknown ?? []).map((lot) => ({ place, lot })),
  );
  if (!lots.length || unsure.length)
    card.appendChild(
      el("p", undefined, partly(page.missing, expiresSoon(places))),
    );
  if (unsure.length) {
    const list = el("ul", "dc-work-list");
    for (const { place, lot } of unsure) {
      const item = el("li", "dc-work-item");
      mark(item, "unsure", lot.lot_code);
      const name = `${lot.item_code}, lot ${lot.lot_code}`;
      item.appendChild(el("strong", undefined, name));
      const when = !lot.expiry
        ? "date not known."
        : `amount not known. ${left({ expiry: lot.expiry }, place.supply.today) < 0 ? "Expired on" : "Expires on"} ${date(lot.expiry)}.`;
      item.appendChild(el("p", undefined, `${place.name}: ${when}`));
      list.appendChild(item);
    }
    card.appendChild(list);
  }
  if (!lots.length) return;
  drawTable(
    page.work,
    card,
    "Stock that expires soon",
    ["Expires", ...places.map((one) => one.name)],
    [
      ...SPANS,
      ...(unsure.some(({ lot }) => !lot.expiry)
        ? [["undated", "Date not known", () => false] as (typeof SPANS)[number]]
        : []),
    ].map(([code, label, test]) => ({
      code,
      label,
      cells: places.map((place) => {
        const known = lots
          .filter((one) => one.place === place && test(one.days))
          .map((one) => one.lot);
        const free = known.filter((lot) => !lot.on_hold);
        const held = known.length - free.length;
        const open = unsure.filter(
          (one) =>
            one.place === place &&
            (one.lot.expiry
              ? test(left({ expiry: one.lot.expiry }, place.supply.today))
              : code === "undated"),
        ).length;
        const doubt = `${number(open)} ${open === 1 ? "lot" : "lots"}, amount not known`;
        const aside = held
          ? `${number(held)} ${held === 1 ? "lot" : "lots"} on hold`
          : "";
        // A hold cannot move, and an unknown amount is not zero.
        const text = [free.length ? worth(free) : "", aside, open ? doubt : ""]
          .filter(Boolean)
          .join(" · ");
        return { text: text || "0" };
      }),
    })),
  );
  const all = page.picked.get("expiring") === "all";
  const list = el("ul", "dc-work-list");
  for (const { place, lot, days } of all ? lots : lots.slice(0, FIRST)) {
    const item = el("li", "dc-work-item");
    mark(item, "expires", lot.lot_code);
    item.appendChild(
      el("strong", undefined, `${lot.item_code}, lot ${lot.lot_code}`),
    );
    item.appendChild(
      el(
        "p",
        undefined,
        `${place.name}: ${number(Number(lot.quantity), 1)} ${lot.base_unit}${lot.value_minor != null && lot.currency ? `, ${money(lot.value_minor, lot.currency)}` : ""}. ${days < 0 ? "Expired on" : "Expires on"} ${date(lot.expiry)}.${lot.on_hold ? " On hold, so it cannot move." : ""}`,
      ),
    );
    list.appendChild(item);
  }
  card.appendChild(list);
  if (lots.length > FIRST)
    card.appendChild(
      button(
        all ? "Show fewer" : `Show all ${lots.length}`,
        "expiring",
        all ? "fewer" : "all",
        () => {
          page.picked.set("expiring", all ? "" : "all");
          page.render();
        },
      ),
    );
}

/** Machines with a fault, those that are out of use first. */
export function drawMachines(page: Page, card: HTMLElement, places: Place[]) {
  const { el } = page.work;
  const rows = places.flatMap((place) =>
    place.supply.machines.map((machine) => ({ place, machine })),
  );
  if (!rows.length) {
    card.appendChild(
      el(
        "p",
        undefined,
        partly(page.missing, "No machine had a fault in the last 90 days."),
      ),
    );
    return;
  }
  const mean = ({ machine }: (typeof rows)[number]): number =>
    machine.repairs ? Number(machine.repair_hours) / machine.repairs : 0;
  rows.sort(
    (a, b) =>
      Number(Boolean(b.machine.open_since)) -
        Number(Boolean(a.machine.open_since)) || mean(b) - mean(a),
  );
  drawTable(
    page.work,
    card,
    "Machines",
    ["Machine", "Centre", "Now", "Faults", "Repairs", "Hours for each repair"],
    rows.map((row, n) => {
      const { place, machine } = row;
      const late =
        machine.due_at != null && Date.parse(machine.due_at) < Date.now();
      return {
        code: `${n}`,
        label: machine.name ?? "Without a name",
        cells: [
          { text: place.name },
          {
            text: machine.open_since
              ? `Out since ${new Date(machine.open_since).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}${late ? ", late" : ""}`
              : "Works",
            low: Boolean(machine.open_since),
          },
          { text: number(machine.faults) },
          { text: number(machine.repairs) },
          { text: machine.repairs ? number(mean(row), 1) : "None finished" },
        ],
      };
    }),
  );
  card.appendChild(
    el(
      "p",
      "dc-work-small",
      "Faults of the last 90 days, from the report until the machine was back in use.",
    ),
  );
}

const STATUS = {
  usable: "Can be used",
  held: "On hold",
  expired: "Expired",
  unknown: "Amount not known",
} as const;
async function findLot(page: Page): Promise<void> {
  const { picked, render } = page;
  const code = (picked.get("lot") ?? "").trim();
  const mine = `${Number(picked.get("lot_asked") ?? 0) + 1}`;
  picked.set("lot_asked", mine);
  // Somebody asked again, or for another lot, in the meantime.
  const old = () => picked.get("lot_asked") !== mine;
  picked.delete("lot_found");
  if (!code || !page.lot) {
    picked.set("lot_note", "Type a lot number first.");
    render();
    return;
  }
  picked.set("lot_note", "Looking at every centre.");
  render();
  try {
    const found = await page.lot(code);
    if (old()) return;
    picked.set("lot_found", JSON.stringify(found));
    picked.delete("lot_note");
  } catch (error) {
    if (old()) return;
    picked.set(
      "lot_note",
      refusal(error) ?? "No answer. Nobody knows yet who used this lot.",
    );
  }
  if (!page.work.closed()) render();
}

const lotCard: Card = {
  name: "lot",
  live: true,
  refresh: (page) => {
    const { picked } = page;
    const kept = picked.get("lot_found");
    const code = kept && (JSON.parse(kept) as LotSearch).lot_code;
    // A hold can be lifted since the search. Also one that still runs is too old.
    if (kept ? code === picked.get("lot")?.trim() : picked.has("lot_note"))
      void findLot(page);
    else picked.delete("lot_found");
  },
  draw: (card, _, page) => {
    const { el, mark, input, button } = page.work;
    const { picked } = page;
    card.appendChild(el("h2", undefined, "Which sessions used a lot?"));
    card.appendChild(
      el(
        "p",
        undefined,
        "For a recall. Type the lot number as it is printed on the box. You see how many sessions used it at each centre. The centre can look up the patients.",
      ),
    );
    const row = el("div", "dc-work-row");
    row.appendChild(
      input("Lot number", "lot", picked.get("lot") ?? "", (value) =>
        picked.set("lot", value),
      ),
    );
    row.appendChild(
      button("Find", "find-lot", "true", () => void findLot(page)),
    );
    card.appendChild(row);
    const note = picked.get("lot_note");
    if (note) {
      const node = el("p", "dc-work-note", note);
      node.setAttribute("role", "status");
      mark(node, "lot-note");
      card.appendChild(node);
    }
    const kept = picked.get("lot_found");
    if (!kept) return;
    const { lot_code, found } = JSON.parse(kept) as LotSearch;
    if (!found.length) {
      const node = el(
        "p",
        "dc-work-note",
        `No centre has a lot ${lot_code}. Check the number. Capital letters count.`,
      );
      node.setAttribute("role", "status");
      card.appendChild(node);
      return;
    }
    // One session can use two items with the same number, so each item has its own sum.
    const totals = new Map<string, number>();
    for (const one of found)
      totals.set(
        one.item_code,
        (totals.get(one.item_code) ?? 0) + one.sessions,
      );
    const used = [...totals].map(
      ([item, total]) =>
        `${totals.size > 1 ? `${item}: ` : ""}${number(total)} ${total === 1 ? "session" : "sessions"} used it.`,
    );
    const open = found.filter(
      (one) =>
        one.status !== "held" &&
        !one.on_hold &&
        // The records can say that nothing is left, although a count found some.
        (one.status === "unknown" ||
          one.amount_unknown ||
          Number(one.on_hand ?? 1) > 0),
    );
    const says = el(
      "p",
      undefined,
      `Lot ${lot_code}${totals.size > 1 ? ". " : ": "}${used.join(" ")}${open.length ? ` It is not on hold at ${listed([...new Set(open.map((one) => one.name))])}. A nurse or manager there can hold it on Stock moves.` : ""}`,
    );
    mark(says, "lot-total", [...totals.values()].join(" "));
    card.appendChild(says);
    drawTable(
      page.work,
      card,
      "Sessions that used the lot",
      ["Centre", "Item", "Sessions", "Patients", "Used", "Left", "State"],
      found.map((one, n) => ({
        code: `lot/${n}`,
        label: one.name,
        cells: [
          one.item_code,
          number(one.sessions),
          number(one.patients),
          one.first_day && one.last_day
            ? `${date(one.first_day)} to ${date(one.last_day)}`
            : "Never",
          one.on_hand == null || one.amount_unknown
            ? null
            : `${number(Number(one.on_hand), 1)} ${one.base_unit}`,
          one.on_hold && one.status !== "held"
            ? `${STATUS[one.status]}, on hold`
            : STATUS[one.status],
        ].map((text) => ({ text })),
      })),
    );
  },
};

const section = (
  name: string,
  heading: string,
  draw: (page: Page, card: HTMLElement, places: Place[]) => void,
): Card => ({
  name,
  draw: (card, both, page) => {
    const { el } = page.work;
    card.appendChild(el("h2", undefined, heading));
    const [field, place] = pickOne(page, "Centre", `${name}_at`, [
      ["", everyone(page.missing)],
      ...both.places.map((one): [string, string] => [one.id, one.name]),
    ]);
    card.appendChild(field);
    draw(
      page,
      card,
      both.places.filter((one) => !place || one.id === place),
    );
  },
});

const CODES = [
  "stock_short",
  "scans",
  "availability",
  "repair",
  "repairs_in_time",
];
const kpis = (): Kpi[] => {
  const all = library(null);
  return CODES.map((code) => all.find((one) => one.code === code)!);
};

export function supplyInShort(both: Both): string[] {
  const n = lastFull(both, "months");
  const [short, , , repair] = kpis();
  const total = both.supply.total.months[n];
  const at = both.places.filter((one) => one.months[n]?.supply.short_days);
  const unknown = both.places
    .filter((one) => !one.months[n]?.supply.stock_days)
    .map((one) => one.name);
  const rest = unknown.length ? ` Unknown at ${listed(unknown)}.` : "";
  const out = both.places.flatMap((one) =>
    one.supply.machines.filter((machine) => machine.open_since),
  );
  const hours = figure(
    repair!,
    both.places.map((one) => one.months[n]),
  );
  return [
    total?.stock_days
      ? total.short_days
        ? `In the last full month, ${listed(at.map((one) => `${one.name} (${shown(short!, figure(short!, [one.months[n]]))})`))} did not have an essential item for every booking on some mornings.${rest}`
        : `In the last full month, ${unknown.length ? "each centre with a known stock" : "every centre"} had the essential items for its bookings on each morning.${rest}`
      : "No centre has kits, bookings and deliveries for a full month yet.",
    expiresSoon(both.places),
    `${out.length ? `${number(out.length)} ${out.length === 1 ? "machine is" : "machines are"} out of use now.` : "No machine is out of use now."}${hours === null ? "" : ` A repair took ${shown(repair!, hours)} on average in the last full month.`}`,
  ];
}

export function mountSupply(
  root: HTMLElement,
  operations: PageOperations,
): () => void {
  return mountPage(root, operations, "Stock and machines", supplyInShort, [
    section("stock", "What is in stock, and how long it lasts", drawStock),
    section("expiring", "What expires soon", drawExpiring),
    lotCard,
    section("machines", "Machines and repairs", drawMachines),
    countedCard(kpis()),
    trendCard(kpis()),
    missingCard(["supply"]),
  ]);
}
