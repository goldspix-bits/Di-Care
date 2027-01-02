import type {
  ArrivalRequest,
  Availability,
  CancelRequest,
  DayPlan,
  LiftRequest,
  ReserveRequest,
  SetAside,
  SettlementRequest,
  Shipment,
  ShipmentBoard,
  ShipmentRequest,
  StockHoldRequest,
} from "../generated/client.ts";
import { QUANTITY } from "../receiving/lines.js";
import { createWork } from "../shell/work.js";
import { fromCode, refusal, toCode } from "../shell/words.js";

type Command<Body> = { key: string; body: Body };
export type MovesOperations = {
  me: string;
  can: (action: string) => boolean;
  readStock: () => Promise<Availability>;
  readBoard: () => Promise<ShipmentBoard>;
  readAside: () => Promise<SetAside>;
  readPlan: (input: { day: string }) => Promise<DayPlan>;
  send: (input: Command<ShipmentRequest>) => Promise<unknown>;
  receive: (
    input: Command<ArrivalRequest> & { transfer_id: string },
  ) => Promise<unknown>;
  settle: (
    input: Command<SettlementRequest> & { transfer_id: string },
  ) => Promise<unknown>;
  reserve: (input: Command<ReserveRequest>) => Promise<unknown>;
  cancel: (
    input: Command<CancelRequest> & { reservation_id: string },
  ) => Promise<unknown>;
  hold: (
    input: Command<StockHoldRequest> & { lot_id: string },
  ) => Promise<unknown>;
  lift: (input: Command<LiftRequest> & { hold_id: string }) => Promise<unknown>;
  createIdempotencyKey?: () => string;
  now?: () => number;
};

const SERIAL = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;
const HOUR = 3_600_000;
const emptySend = () => ({ lot: "", to: "", quantity: "", labels: "" });
const emptyBlock = () => ({ lot: "", quantity: "", hours: "24", reason: "" });
const emptyAnswer = () => ({ amount: "", outcome: "", reason: "" });

const placeKey = (place: ShipmentBoard["places"][number]): string =>
  `${place.site_id}/${place.entity_id ?? "site"}`;

type Counted = { quantity: string | null; serials: string[] };
const labelsIn = (text: string): string[] =>
  text
    .split(/[\s,;]+/)
    .filter(Boolean)
    .map((value) => value.toUpperCase());

/** A quantity or labels. Null if it is neither, or both. */
function counted(quantity: string, labels: string): Counted | null {
  const amount = quantity.trim();
  const serials = labelsIn(labels);
  if (Boolean(amount) === Boolean(serials.length)) return null;
  if (amount && (!QUANTITY.test(amount) || !/[1-9]/.test(amount))) return null;
  if (
    serials.some((value) => !SERIAL.test(value)) ||
    new Set(serials).size !== serials.length
  )
    return null;
  return { quantity: amount || null, serials };
}

/** What a day needs, goods between places, and stock that is set aside. */
export function mountMoves(
  root: HTMLElement,
  operations: MovesOperations,
): () => void {
  const { can } = operations;
  const clock = () => (operations.now ?? Date.now)();
  const at = () => new Date(clock()).toISOString();
  let stock: Availability | null = null;
  let board: ShipmentBoard | null = null;
  let aside: SetAside | null = null;
  let plan: DayPlan | null = null;
  let planTrouble: string | null = null;
  let day = "";
  let trouble: string | null = null;
  let latest = 0;
  let planned = 0;
  let draft = emptySend();
  let block = emptyBlock();
  const answers = new Map<string, ReturnType<typeof emptyAnswer>>();
  const work = createWork(root, {
    render,
    look,
    refusals: {
      already_received: "Somebody entered this arrival before.",
      insufficient_stock: "Less than that can be used now.",
      item_differs:
        "This item is counted in another unit here. Ask the warehouse.",
      label_not_on_way: "One of these labels is not on its way in this parcel.",
      labelled_stock: "These units have labels. Scan the label of each one.",
      lot_expired: "This lot has expired.",
      lot_expiry_differs:
        "This lot is known here with another expiry date. Ask the warehouse.",
      lot_held: "This lot is on hold.",
      more_than_sent: "That is more than what is still open.",
      stock_unknown: "The stock of this lot is not known. Count it first.",
      unit_not_sendable:
        "Only units that were never used and belong to this lot can be sent.",
    },
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
  });
  const { el, mark, button, part } = work;
  work.add("plan", "dc-work-card");
  work.add("board", "dc-work-card");
  if (can("stock.transfer")) work.add("send", "dc-work-card");
  if (can("stock.reserve") || can("stock.hold"))
    work.add("block", "dc-work-card");
  work.add("aside", "dc-work-card");

  async function look(): Promise<void> {
    const mine = ++latest;
    try {
      const found = await Promise.all([
        operations.readStock(),
        operations.readBoard(),
        operations.readAside(),
      ]);
      if (work.closed() || mine !== latest) return;
      [stock, board, aside] = found;
      trouble = null;
      if (!day) {
        // The next day at this place, as the server sees it.
        const next = new Date(`${stock.day}T00:00:00Z`);
        next.setUTCDate(next.getUTCDate() + 1);
        day = next.toISOString().slice(0, 10);
      }
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      trouble = refusal(error) ?? "No answer. This page may be out of date.";
    }
    render();
    if (day) await lookPlan();
  }

  async function lookPlan(): Promise<void> {
    const mine = ++planned;
    try {
      const found = await operations.readPlan({ day });
      if (work.closed() || mine !== planned) return;
      plan = found;
      planTrouble = null;
    } catch (error) {
      if (work.closed() || mine !== planned) return;
      plan = null;
      planTrouble = refusal(error) ?? "No answer. Look again.";
    }
    render();
  }

  function lots(all: boolean): [string, string][] {
    return (stock?.items ?? []).flatMap((item) =>
      item.lots
        .filter((lot) => (all ? Number(lot.on_hand) > 0 : Number(lot.usable)))
        .map((lot): [string, string] => [
          lot.lot_id,
          `${item.code}, lot ${lot.lot_code}, ${all ? lot.on_hand : lot.usable} ${item.base_unit}${lot.status === "usable" ? "" : ` (${lot.status})`}`,
        ]),
    );
  }

  function send(): void {
    const goods = counted(draft.quantity, draft.labels);
    const to = board?.places.find((place) => placeKey(place) === draft.to);
    if (!draft.lot || !draft.to || !to || !goods) {
      work.invalid(
        "send",
        "Choose the lot and the place, and enter either a quantity or each label once.",
      );
      return;
    }
    const body: ShipmentRequest = {
      sent_at: at(),
      lot_id: draft.lot,
      to_site_id: to.site_id,
      to_entity_id: to.entity_id,
      ...goods,
    };
    void work.submit("send", async (key) => {
      await operations.send({ key, body });
      draft = emptySend();
      return `Sent to ${to.name}. It is out of stock here now.`;
    });
  }

  const answerFor = (shipment: Shipment) => {
    const found = answers.get(shipment.transfer_id) ?? emptyAnswer();
    answers.set(shipment.transfer_id, found);
    return found;
  };
  const goodsOf = (shipment: Shipment, amount: string) =>
    shipment.open_serials.length ? counted("", amount) : counted(amount, "");

  function receive(shipment: Shipment, all: boolean): void {
    const goods: Counted | null = all
      ? {
          quantity: shipment.open_serials.length ? null : shipment.open,
          serials: shipment.open_serials,
        }
      : goodsOf(shipment, answerFor(shipment).amount);
    if (!goods) {
      work.invalid(
        "board",
        shipment.open_serials.length
          ? "Scan the label of each unit that arrived."
          : "Enter how much arrived.",
      );
      return;
    }
    const { transfer_id } = shipment;
    const body: ArrivalRequest = { received_at: at(), ...goods };
    void work.submit("board", async (key) => {
      await operations.receive({ transfer_id, key, body });
      answers.delete(transfer_id);
      return "The arrival is saved. It can be used here now.";
    });
  }

  function settle(shipment: Shipment): void {
    const answer = answerFor(shipment);
    const goods = goodsOf(shipment, answer.amount);
    const reason = toCode(answer.reason);
    const { outcome } = answer;
    if (!goods || !reason || (outcome !== "back" && outcome !== "lost")) {
      work.invalid(
        "board",
        "Enter what you settle, say where it is, and give the reason.",
      );
      return;
    }
    const { transfer_id } = shipment;
    const body: SettlementRequest = {
      settled_at: at(),
      outcome,
      reason,
      ...goods,
    };
    void work.submit("board", async (key) => {
      await operations.settle({ transfer_id, key, body });
      answers.delete(transfer_id);
      return outcome === "back"
        ? "It is back in stock here."
        : "It is given up, with your reason.";
    });
  }

  function reserve(): void {
    const quantity = block.quantity.trim();
    const hours = Number(block.hours);
    if (
      !block.lot ||
      !QUANTITY.test(quantity) ||
      !/[1-9]/.test(quantity) ||
      !(hours > 0 && hours <= 720)
    ) {
      work.invalid(
        "block",
        "Choose the lot, and enter a quantity and 1 to 720 hours.",
      );
      return;
    }
    const lot_id = block.lot;
    const now = clock();
    void work.submit("block", async (key) => {
      await operations.reserve({
        key,
        body: {
          reserved_at: new Date(now).toISOString(),
          lot_id,
          quantity,
          // It stands for nothing but itself.
          source_ref: key,
          expires_at: new Date(now + hours * HOUR).toISOString(),
        },
      });
      block = emptyBlock();
      return "It is reserved.";
    });
  }

  function hold(): void {
    const reason = toCode(block.reason);
    if (!block.lot || !reason) {
      work.invalid("block", "Choose the lot and say why nobody may use it.");
      return;
    }
    const lot_id = block.lot;
    const body: StockHoldRequest = { held_at: at(), reason };
    void work.submit("block", async (key) => {
      await operations.hold({ lot_id, key, body });
      block = emptyBlock();
      return "The whole lot is on hold.";
    });
  }

  function drawShipment(
    card: HTMLElement,
    shipment: Shipment,
    busy: boolean,
  ): void {
    const incoming = shipment.direction === "incoming";
    const row = el("div", "dc-work-item");
    mark(row, "shipment", `${shipment.direction}/${shipment.lot_code}`);
    row.appendChild(
      el(
        "strong",
        undefined,
        `${incoming ? "From" : "To"} ${shipment.other.name}: ${shipment.open} ${shipment.base_unit} ${shipment.item_code}, lot ${shipment.lot_code}`,
      ),
    );
    row.appendChild(
      el(
        "p",
        undefined,
        `Sent ${new Date(shipment.sent_at).toLocaleString()}. ${shipment.received === null ? "Not received yet." : `${shipment.received} of ${shipment.sent} arrived.`}${shipment.open_serials.length ? ` Labels: ${shipment.open_serials.join(", ")}` : ""}`,
      ),
    );
    const arrived = shipment.received !== null;
    if (can("stock.transfer") && !(incoming && arrived)) {
      const answer = answerFor(shipment);
      const id = shipment.lot_code;
      const amount = shipment.open_serials.length
        ? "the label of each unit"
        : "the quantity";
      if (incoming)
        row.appendChild(
          button(
            "Everything arrived",
            "receive-all",
            id,
            () => receive(shipment, true),
            busy,
          ),
        );
      row.appendChild(
        work.input(
          incoming
            ? `If something is missing: ${amount} that arrived`
            : `Settle what did not arrive: ${amount}`,
          `amount-${id}`,
          answer.amount,
          (value) => (answer.amount = value),
          { disabled: busy },
        ),
      );
      if (incoming)
        row.appendChild(
          button(
            "Save what arrived",
            "receive-part",
            id,
            () => receive(shipment, false),
            busy,
          ),
        );
      else {
        row.appendChild(
          work.choice(
            "Where is it?",
            `outcome-${id}`,
            answer.outcome,
            [
              ["", "Choose"],
              ["back", "Here again, put it back into stock"],
              ["lost", "Lost"],
            ],
            (value) => (answer.outcome = value),
            busy,
          ),
        );
        row.appendChild(
          work.input(
            "Reason",
            `reason-${id}`,
            answer.reason,
            (value) => (answer.reason = value),
            { disabled: busy, code: true },
          ),
        );
        row.appendChild(
          button("Settle it", "settle", id, () => settle(shipment), busy),
        );
      }
    } else if (incoming)
      row.appendChild(
        el("p", undefined, "The sender has to settle what is missing."),
      );
    card.appendChild(row);
  }

  function render(): void {
    if (work.closed()) return;
    part("plan", [plan, planTrouble, day, trouble], (card) => {
      card.appendChild(el("h2", undefined, "What a day needs"));
      const problem = trouble ?? planTrouble;
      if (problem) {
        const node = el("p", "dc-work-note dc-work-bad", problem);
        node.setAttribute("role", "alert");
        mark(node, "trouble");
        card.appendChild(node);
      }
      card.appendChild(
        work.input("Day", "plan-day", day, (value) => (day = value), {
          type: "date",
          changed: () => {
            // What another day needs is not what this one needs.
            planned++;
            plan = planTrouble = null;
            render();
            if (day) void lookPlan();
          },
        }),
      );
      card.appendChild(button("Look again", "look", "true", () => void look()));
      if (!plan) return;
      card.appendChild(
        el(
          "p",
          undefined,
          `${plan.sessions} sessions are booked and have not started.`,
        ),
      );
      const line = (name: string, short: string | null, text: string) => {
        const node = el(
          "p",
          `dc-work-note ${short === "0" ? "dc-work-good" : "dc-work-bad"}`,
          text,
        );
        mark(node, "need", `${name}/${short ?? "unknown"}`);
        card.appendChild(node);
      };
      const missing = String(plan.dialyzers_short);
      line(
        "dialyzers",
        missing,
        `Dialyzers: ${plan.dialyzers_ready} ready${missing === "0" ? "" : `, ${missing} short`}`,
      );
      for (const kit of plan.kits) {
        card.appendChild(
          el("h3", undefined, `If every session uses kit ${kit.code}`),
        );
        for (const need of kit.lines)
          line(
            need.item_code,
            need.short,
            `${need.item_code}: ${need.needed} ${need.base_unit} needed, ${need.usable === null ? "stock not known, count it" : `${need.usable} usable${need.short === "0" ? "" : `, ${need.short} short`}`}`,
          );
      }
    });

    const moving = work.busy("board");
    part("board", [board, moving], (card) => {
      card.appendChild(el("h2", undefined, "On the way"));
      work.result(card, "board");
      if (!board) return;
      if (!board.shipments.length)
        card.appendChild(el("p", undefined, "Nothing is on its way."));
      for (const shipment of board.shipments)
        drawShipment(card, shipment, moving);
    });

    const sending = work.busy("send");
    part("send", [stock, board?.places, sending], (card) => {
      card.appendChild(el("h2", undefined, "Send stock to another place"));
      work.result(card, "send");
      if (!stock || !board) return;
      const disabled = { disabled: sending };
      card.appendChild(
        work.choice(
          "Lot",
          "send-lot",
          draft.lot,
          [["", "Choose the lot"], ...lots(false)],
          (value) => (draft.lot = value),
          sending,
        ),
      );
      card.appendChild(
        work.choice(
          "To",
          "send-to",
          draft.to,
          [
            ["", "Choose the place"],
            ...board.places.map((place): [string, string] => [
              placeKey(place),
              place.name,
            ]),
          ],
          (value) => (draft.to = value),
          sending,
        ),
      );
      card.appendChild(
        work.input(
          "Quantity, for goods without labels",
          "send-quantity",
          draft.quantity,
          (value) => (draft.quantity = value),
          disabled,
        ),
      );
      card.appendChild(
        work.input(
          "Or the label of each unit",
          "send-labels",
          draft.labels,
          (value) => (draft.labels = value),
          disabled,
        ),
      );
      card.appendChild(button("Send it", "send", "true", send, sending));
    });

    const blocking = work.busy("block");
    part("block", [stock, blocking], (card) => {
      card.appendChild(el("h2", undefined, "Set stock aside"));
      work.result(card, "block");
      if (!stock) return;
      const disabled = { disabled: blocking };
      card.appendChild(
        work.choice(
          "Lot",
          "block-lot",
          block.lot,
          [["", "Choose the lot"], ...lots(true)],
          (value) => (block.lot = value),
          blocking,
        ),
      );
      if (can("stock.reserve")) {
        card.appendChild(
          work.input(
            "Quantity to reserve",
            "block-quantity",
            block.quantity,
            (value) => (block.quantity = value),
            disabled,
          ),
        );
        card.appendChild(
          work.input(
            "For how many hours",
            "block-hours",
            block.hours,
            (value) => (block.hours = value),
            disabled,
          ),
        );
        card.appendChild(
          button("Reserve it", "reserve", "true", reserve, blocking),
        );
      }
      if (can("stock.hold")) {
        card.appendChild(
          work.input(
            "Or why nobody may use this lot",
            "block-reason",
            block.reason,
            (value) => (block.reason = value),
            { ...disabled, code: true },
          ),
        );
        card.appendChild(
          button("Hold the whole lot", "hold", "true", hold, blocking),
        );
      }
    });

    const freeing = work.busy("aside");
    part("aside", [aside, freeing], (card) => {
      if (!aside) return;
      card.appendChild(el("h2", undefined, "Reserved and on hold"));
      work.result(card, "aside");
      if (!aside.reservations.length && !aside.holds.length)
        card.appendChild(el("p", undefined, "Nothing is set aside."));
      for (const hold of aside.holds) {
        const row = el("div", "dc-work-item");
        mark(row, "held", hold.lot_code);
        row.appendChild(
          el(
            "p",
            undefined,
            `On hold: ${hold.item_code}, lot ${hold.lot_code}. ${fromCode(hold.reason)}, since ${new Date(hold.held_at).toLocaleString()}.`,
          ),
        );
        if (can("stock.hold"))
          row.appendChild(
            button(
              "Lift the hold",
              "lift",
              hold.lot_code,
              () => {
                const body: LiftRequest = { lifted_at: at() };
                void work.submit("aside", async (key) => {
                  await operations.lift({ hold_id: hold.hold_id, key, body });
                  return `Lot ${hold.lot_code} is no longer held for this.`;
                });
              },
              freeing,
            ),
          );
        card.appendChild(row);
      }
      for (const kept of aside.reservations) {
        const row = el("div", "dc-work-item");
        mark(row, "reserved", kept.lot_code);
        row.appendChild(
          el(
            "p",
            undefined,
            `Reserved: ${kept.quantity} ${kept.base_unit} ${kept.item_code}, lot ${kept.lot_code}, until ${new Date(kept.expires_at).toLocaleString()}.`,
          ),
        );
        if (can("stock.reserve"))
          row.appendChild(
            button(
              "Free it",
              "free",
              kept.lot_code,
              () => {
                const body: CancelRequest = { cancelled_at: at() };
                const { reservation_id } = kept;
                void work.submit("aside", async (key) => {
                  await operations.cancel({ reservation_id, key, body });
                  return "It is free again.";
                });
              },
              freeing,
            ),
          );
        card.appendChild(row);
      }
    });
  }

  render();
  void look();
  return work.close;
}
