import { localDate } from "../roster/roster.js";
import { keepFocus } from "../shell/focus.js";
import {
  fromCode,
  GAPS,
  plain,
  READINESS,
  refusal,
  REVIEWS,
  toCode,
} from "./contract.js";
import { CENTRE_STYLES } from "./styles.js";
import type {
  CentreOperations,
  Fault,
  KitRecipe,
  LoopView,
  ShiftReadiness,
  StationView,
} from "./types.ts";

const LOOK_EVERY = 10_000;
// As long as the writer's lease. After that, a hold may exist that nobody saw.
const TRUSTED_FOR = 30_000;

type Gap = ShiftReadiness["gaps"][number];
type Seen = {
  // When the question was sent, so the answer is never older than this.
  at: number;
  stations: StationView[];
  loops: Map<string, LoopView>;
  faults: Fault[];
  shift: ShiftReadiness | null;
  shiftName: string;
};
// One command. It keeps its key and its content until an answer settles it.
type Sent = {
  key: string;
  run: (key: string) => Promise<string>;
  lost: boolean;
};

export function mountCentre(
  root: HTMLElement,
  operations: CentreOperations,
): () => void {
  const doc = root.ownerDocument;
  const { can } = operations;
  const controller = new AbortController();
  const { signal } = controller;
  const nextKey =
    operations.createIdempotencyKey ?? (() => globalThis.crypto.randomUUID());
  const now = operations.now ?? (() => Date.now());
  const every =
    operations.every ??
    ((milliseconds, action) => {
      const timer = setInterval(action, milliseconds);
      return () => clearInterval(timer);
    });

  let disposed = false;
  let turns = 0;
  let applied = 0;
  let seen: Seen | null = null;
  let problem: string | null = null;
  let kits: KitRecipe[] = [];
  const sent = new Map<string, Sent>();
  const said = new Map<string, { ok: boolean; text: string }>();
  const day = {
    date: operations.initialServiceDate ?? localDate(new Date(now())),
    shift: "AM",
    recipe: "",
  };
  const reading = { meter: "", value: "", unit: "" };
  const fault = { asset: "", station: "", reason: "", owner: "", due: "" };
  const staff = { present: "", needed: "" };
  const owners = new Map<string, { owner: string; due: string }>();
  const outcomes = new Map<string, string>();

  const iso = (): string => new Date(now()).toISOString();
  const clock = (value: string | number): string =>
    new Date(value).toLocaleString();
  const shiftName = (): string => `${day.date}/${day.shift}/${day.recipe}`;
  const fresh = (): boolean =>
    seen !== null && problem === null && now() - seen.at <= TRUSTED_FOR;

  // The drawing helpers.
  function el<K extends keyof HTMLElementTagNameMap>(
    tag: K,
    className?: string,
    text?: string,
  ): HTMLElementTagNameMap[K] {
    const node = doc.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function mark(node: HTMLElement, name: string, value = "true"): void {
    node.setAttribute(`data-${name}`, value);
  }
  function button(
    text: string,
    name: string,
    value: string,
    action: () => void,
    disabled = false,
  ): HTMLButtonElement {
    const node = el("button", "dc-cen-btn", text);
    node.type = "button";
    node.disabled = disabled;
    mark(node, name, value);
    node.addEventListener("click", action, { signal });
    return node;
  }
  function input(
    text: string,
    name: string,
    value: string,
    keep: (value: string) => void,
    options: { type?: string; disabled?: boolean; changed?: () => void } = {},
  ): HTMLElement {
    const label = el("label", "dc-cen-field", text);
    const node = el("input");
    node.type = options.type ?? "text";
    node.value = value;
    node.disabled = options.disabled ?? false;
    mark(node, `field-${name}`);
    node.addEventListener("input", () => keep(node.value), { signal });
    if (options.changed)
      node.addEventListener("change", options.changed, { signal });
    label.appendChild(node);
    return label;
  }
  function choice(
    text: string,
    name: string,
    value: string,
    options: [string, string][],
    keep: (value: string) => void,
    disabled = false,
  ): HTMLElement {
    const label = el("label", "dc-cen-field", text);
    const node = el("select");
    node.disabled = disabled;
    mark(node, `field-${name}`);
    for (const [code, shown] of options) {
      const option = el("option", undefined, shown);
      option.value = code;
      option.selected = code === value;
      node.appendChild(option);
    }
    node.addEventListener("change", () => keep(node.value), { signal });
    label.appendChild(node);
    return label;
  }
  function ownerFields(
    name: string,
    held: { owner: string; due: string },
    disabled: boolean,
  ): HTMLElement {
    const row = el("div", "dc-cen-row");
    row.appendChild(
      input(
        "Owner (person ID)",
        `owner-${name}`,
        held.owner,
        (value) => {
          held.owner = value.trim();
        },
        { disabled },
      ),
    );
    row.appendChild(
      button(
        "Me",
        "owner-me",
        name,
        () => {
          held.owner = operations.me;
          drawn.clear();
          render();
        },
        disabled,
      ),
    );
    row.appendChild(
      input(
        "Due",
        `due-${name}`,
        held.due,
        (value) => {
          held.due = value;
        },
        { type: "datetime-local", disabled },
      ),
    );
    return row;
  }

  // Each part is redrawn only when what it shows has changed. Typing survives.
  const style = el("style", undefined, CENTRE_STYLES);
  const view = el("div", "dc-cen");
  const drawn = new Map<string, string>();
  const parts = new Map<string, [HTMLElement, ReturnType<typeof keepFocus>]>();
  function part(
    name: string,
    shows: unknown,
    build: (card: HTMLElement) => void,
  ) {
    const found = parts.get(name);
    if (!found) return;
    const signature = JSON.stringify([shows, sent.get(name), said.get(name)]);
    if (drawn.get(name) === signature) return;
    drawn.set(name, signature);
    const [card, focusKept] = found;
    focusKept(() => {
      card.replaceChildren();
      build(card);
    });
  }

  // Looking.
  async function look(): Promise<void> {
    const turn = ++turns;
    const at = now();
    const name = shiftName();
    let next: Seen | null = null;
    let failed: string | null = null;
    try {
      const [{ stations }, { faults }, shift] = await Promise.all([
        can("station.read")
          ? operations.readStations()
          : { stations: [] as StationView[] },
        can("fault.read")
          ? operations.readOutages()
          : { faults: [] as Fault[] },
        can("handover.read") && day.date && day.shift
          ? operations.readShift({
              service_date: day.date,
              shift_code: day.shift,
              recipe_id: day.recipe || null,
            })
          : null,
      ]);
      const loops = new Map<string, LoopView>();
      if (can("loop.read"))
        await Promise.all(
          [...new Set(stations.map((station) => station.loop_id))].map(
            async (loop_id) => {
              loops.set(loop_id, await operations.readLoop({ loop_id }));
            },
          ),
        );
      next = { at, stations, loops, faults, shift, shiftName: name };
    } catch (error) {
      failed = refusal(error) ?? "No connection to the server.";
    }
    // A slow answer never replaces a later one.
    if (disposed || turn < applied) return;
    applied = turn;
    if (next) seen = next;
    problem = failed;
    render();
  }

  // Doing.
  async function submit(
    name: string,
    run: (key: string) => Promise<string>,
  ): Promise<void> {
    const known = sent.get(name);
    if (known && !known.lost) return;
    const job = known ?? { key: nextKey(), run, lost: false };
    job.lost = false;
    sent.set(name, job);
    said.delete(name);
    render();
    try {
      const text = await job.run(job.key);
      if (disposed) return;
      sent.delete(name);
      said.set(name, { ok: true, text });
      render();
      await look();
    } catch (error) {
      if (disposed) return;
      const text = refusal(error);
      if (text === null) job.lost = true;
      else {
        sent.delete(name);
        said.set(name, { ok: false, text });
      }
      render();
      if (text !== null) await look();
    }
  }
  function invalid(name: string, text: string): void {
    said.set(name, { ok: false, text });
    render();
  }
  function result(card: HTMLElement, name: string): void {
    const job = sent.get(name);
    const text = said.get(name);
    if (job && !job.lost) {
      const node = el("p", "dc-cen-note", "Sending. This is not saved yet.");
      node.setAttribute("role", "status");
      mark(node, "sending", name);
      card.appendChild(node);
    } else if (job) {
      const node = el(
        "p",
        "dc-cen-note dc-cen-bad",
        "No answer arrived. Nobody knows yet whether this was saved.",
      );
      node.setAttribute("role", "alert");
      mark(node, "unanswered", name);
      card.appendChild(node);
      card.appendChild(
        button("Try again (same request)", "retry", name, () => {
          void submit(name, job.run);
        }),
      );
    } else if (text) {
      const node = el(
        "p",
        `dc-cen-note ${text.ok ? "dc-cen-good" : "dc-cen-bad"}`,
        text.text,
      );
      node.setAttribute("role", text.ok ? "status" : "alert");
      mark(node, text.ok ? "saved" : "refused", name);
      card.appendChild(node);
    }
  }

  // What stops a new session on this station, or null. The server decides again.
  function blocked(station: StationView): string | null {
    if (!fresh() || !seen) return "Unknown";
    if (station.out_of_service) return "Out of service";
    if (station.readiness !== "released") return READINESS[station.readiness];
    const loop = seen.loops.get(station.loop_id);
    if (loop && loop.readiness !== "released") return READINESS[loop.readiness];
    if (loop && loop.holds.length > 0) return READINESS.held;
    return null;
  }

  function drawBanner(): void {
    const held = [...(seen?.loops.values() ?? [])].filter(
      (loop) => loop.readiness === "held" || loop.holds.length > 0,
    );
    const known = fresh();
    part("banner", [known, problem, seen === null, held], (card) => {
      if (!seen && !problem) {
        const node = el("p", "dc-cen-note", "Looking at the centre…");
        node.setAttribute("role", "status");
        card.appendChild(node);
        return;
      }
      if (!known) {
        const node = el("div", "dc-cen-banner dc-cen-bad");
        node.setAttribute("role", "alert");
        mark(node, "centre-unknown");
        node.appendChild(
          el("strong", undefined, problem ?? "The last look is too old."),
        );
        node.appendChild(
          el(
            "p",
            undefined,
            seen
              ? `Last seen ${clock(seen.at)}. A hold may exist that this page does not know. Do not start anybody from it.`
              : "Nothing is known about the water loops. Do not start anybody from this page.",
          ),
        );
        card.appendChild(node);
      }
      for (const loop of held) {
        const node = el("div", "dc-cen-banner dc-cen-bad");
        node.setAttribute("role", "alert");
        mark(node, "hold", loop.loop_id);
        node.appendChild(
          el("strong", undefined, `Water loop ${loop.loop_id} is on hold.`),
        );
        const since = loop.holds.map((hold) => hold.opened_at).sort()[0];
        node.appendChild(
          el(
            "p",
            undefined,
            `${since ? `Since ${clock(since)}. ` : ""}No new session can start on it. Running sessions can be ended. Only a release ends the hold.`,
          ),
        );
        card.appendChild(node);
      }
    });
  }

  function drawStations(): void {
    if (!can("station.read")) return;
    const rows = (seen?.stations ?? []).map(
      (station) =>
        [station.station_id, station.loop_id, blocked(station)] as const,
    );
    part("stations", [seen === null, rows], (card) => {
      card.appendChild(el("h2", undefined, "Stations"));
      if (seen && rows.length === 0)
        card.appendChild(el("p", undefined, "This site has no stations."));
      const list = el("ul", "dc-cen-list");
      for (const [station, loop, why] of rows) {
        const item = el("li", "dc-cen-item");
        mark(item, "station", station);
        const badge = el(
          "span",
          `dc-cen-badge ${why ? "dc-cen-bad" : "dc-cen-good"}`,
          why ? `Start blocked: ${why}` : "Can start",
        );
        mark(badge, "start", why ? "blocked" : "allowed");
        item.appendChild(badge);
        item.appendChild(el("div", undefined, `Station ${station}`));
        item.appendChild(el("div", "dc-cen-small", `Water loop ${loop}`));
        list.appendChild(item);
      }
      card.appendChild(list);
    });
  }

  function drawLoops(): void {
    if (!can("loop.read")) return;
    const loops = [...(seen?.loops.values() ?? [])].map((loop) => ({
      ...loop,
      checked_at: "",
    }));
    const known = fresh();
    part("loops", [loops, known], (card) => {
      card.appendChild(el("h2", undefined, "Water loops"));
      for (const loop of loops) {
        const item = el("div", "dc-cen-item");
        const state = known ? loop.readiness : "unknown";
        mark(item, "loop", `${loop.loop_id}/${state}`);
        item.appendChild(
          el("strong", undefined, `${loop.loop_id}: ${READINESS[state]}`),
        );
        if (loop.policy_revision === null)
          item.appendChild(
            el("p", undefined, "This site has not approved a release policy."),
          );
        for (const check of loop.checks) {
          const late =
            check.captured_at !== null &&
            now() - Date.parse(check.captured_at) >
              check.max_age_minutes * 60_000;
          const what =
            check.value === null || check.captured_at === null
              ? "No reading yet"
              : `${plain(check.value)} ${check.reading_unit ?? ""}, read ${clock(check.captured_at)}`;
          const flaw = check.review
            ? `Cannot be used, because ${REVIEWS[check.review]}.`
            : late
              ? "Too old."
              : "";
          const line = el(
            "p",
            undefined,
            `${fromCode(check.kind)}: ${what}. At most ${plain(check.maximum)} ${check.unit}. ${flaw}`,
          );
          mark(
            line,
            "check",
            `${check.kind}/${check.value === null ? "missing" : check.review ? "review" : late ? "old" : "read"}`,
          );
          item.appendChild(line);
        }
        card.appendChild(item);
      }
    });
  }

  function drawReading(): void {
    if (!can("reading.record")) return;
    const busy = sent.has("reading");
    part("reading", null, (card) => {
      card.appendChild(el("h2", undefined, "Record a reading"));
      result(card, "reading");
      const keep = (field: keyof typeof reading) => (value: string) => {
        reading[field] = value.trim();
      };
      const row = el("div", "dc-cen-row");
      for (const [text, name] of [
        ["Meter (from its label)", "meter"],
        ["Value as shown", "value"],
        ["Unit as shown", "unit"],
      ] as const)
        row.appendChild(
          input(text, name, reading[name], keep(name), { disabled: busy }),
        );
      card.appendChild(row);
      card.appendChild(
        button("Save reading", "save-reading", "true", saveReading, busy),
      );
    });
  }
  function saveReading(): void {
    if (!reading.meter || !reading.value || !reading.unit) {
      invalid("reading", "Enter the meter, its value and the unit.");
      return;
    }
    const body = {
      meter_id: reading.meter,
      value: reading.value,
      unit: reading.unit,
      captured_at: iso(),
    };
    void submit("reading", async (key) => {
      const saved = await operations.recordReading({ key, body });
      reading.value = "";
      if (saved.held)
        return "Saved. The value is above the limit, so the loop is on hold now.";
      if (saved.review)
        return `Saved, but it cannot be used, because ${REVIEWS[saved.review]}. Read the meter again.`;
      return "Saved. A reading never ends a hold.";
    });
  }

  function drawFaults(): void {
    if (!can("fault.read")) return;
    const faults = seen?.faults ?? [];
    const stations = (seen?.stations ?? []).map((s) => s.station_id);
    const busy = sent.has("faults");
    const late = faults.map((found) => Date.parse(found.due_at) < now());
    part("faults", [faults, stations, late], (card) => {
      card.appendChild(el("h2", undefined, "Out of service"));
      result(card, "faults");
      if (seen && faults.length === 0)
        card.appendChild(el("p", undefined, "Nothing is out of service."));
      faults.forEach((found, n) => {
        const item = el("div", "dc-cen-item");
        mark(item, "fault", found.fault_id);
        item.appendChild(el("strong", undefined, fromCode(found.reason)));
        item.appendChild(
          el(
            "p",
            undefined,
            `Asset ${found.asset_id}${found.station_id ? `, station ${found.station_id}` : ""}. Owner ${found.owner_id}, due ${clock(found.due_at)}${late[n] ? " (overdue)" : ""}.`,
          ),
        );
        if (can("fault.return"))
          item.appendChild(
            button(
              "Back in service",
              "return",
              found.fault_id,
              () => {
                const body = { returned_at: iso() };
                void submit("faults", async (key) => {
                  await operations.returnAsset({
                    fault_id: found.fault_id,
                    key,
                    body,
                  });
                  return "Back in service. This releases no water loop.";
                });
              },
              busy,
            ),
          );
        card.appendChild(item);
      });
      if (!can("fault.open")) return;
      card.appendChild(el("h3", undefined, "Take something out of service"));
      const row = el("div", "dc-cen-row");
      row.appendChild(
        input(
          "Asset (from its label)",
          "asset",
          fault.asset,
          (value) => {
            fault.asset = value.trim();
          },
          { disabled: busy },
        ),
      );
      row.appendChild(
        choice(
          "Station it stops",
          "station",
          fault.station,
          [["", "None"], ...stations.map((s): [string, string] => [s, s])],
          (value) => {
            fault.station = value;
          },
          busy,
        ),
      );
      row.appendChild(
        input(
          "What is wrong",
          "reason",
          fault.reason,
          (value) => {
            fault.reason = value;
          },
          { disabled: busy },
        ),
      );
      card.appendChild(row);
      card.appendChild(ownerFields("fault", fault, busy));
      card.appendChild(
        button("Take out of service", "save-fault", "true", saveFault, busy),
      );
    });
  }
  function saveFault(): void {
    const reason = toCode(fault.reason);
    if (!fault.asset || !reason || !fault.owner || !fault.due) {
      invalid(
        "faults",
        "Enter the asset, what is wrong, an owner and a due time.",
      );
      return;
    }
    const asset_id = fault.asset;
    const body = {
      observed_at: iso(),
      station_id: fault.station || null,
      reason,
      owner_id: fault.owner,
      due_at: new Date(fault.due).toISOString(),
    };
    void submit("faults", async (key) => {
      await operations.openOutage({ asset_id, key, body });
      Object.assign(fault, { asset: "", station: "", reason: "", due: "" });
      return "Out of service. New sessions on its station are blocked.";
    });
  }

  // What will be missing once the staff numbers below are saved with the check.
  function missing(shift: ShiftReadiness): Gap[] {
    const found = shift.gaps.filter((gap) => !gap.startsWith("staff_"));
    const [present, needed] = [staff.present, staff.needed].map((value) =>
      /^\d{1,4}$/.test(value.trim()) ? Number(value) : null,
    );
    if (present === null || needed === null) found.push("staff_unknown");
    else if (present < needed) found.push("staff_short");
    return found;
  }

  function drawShift(): void {
    if (!can("handover.read")) return;
    const shift = seen?.shiftName === shiftName() ? seen.shift : null;
    const busy = sent.has("shift");
    const editable = can("handover.record");
    const shown = shift && { ...shift, as_of: "" };
    const late = (shift?.tasks ?? []).map((t) => Date.parse(t.due_at) < now());
    const gaps = shift ? (editable ? missing(shift) : shift.gaps) : [];
    part("shift", [shown, late, gaps, kits.length, shiftName()], (card) => {
      card.appendChild(el("h2", undefined, "Shift and handover"));
      result(card, "shift");
      const row = el("div", "dc-cen-row");
      const change = (field: keyof typeof day) => (value: string) => {
        day[field] = value.trim();
      };
      const again = (): void => {
        said.delete("shift");
        render();
        void look();
      };
      row.appendChild(
        input("Day", "date", day.date, change("date"), {
          type: "date",
          disabled: busy,
          changed: again,
        }),
      );
      row.appendChild(
        input("Shift", "shift", day.shift, change("shift"), {
          disabled: busy,
          changed: again,
        }),
      );
      if (kits.length > 0)
        row.appendChild(
          choice(
            "Kit",
            "recipe",
            day.recipe || shift?.recipe_id || "",
            [
              ["", "Not chosen"],
              ...kits.map((kit): [string, string] => [
                kit.recipe_id,
                `${kit.code}, revision ${kit.revision}`,
              ]),
            ],
            (value) => {
              day.recipe = value;
              again();
            },
            busy,
          ),
        );
      card.appendChild(row);
      if (!shift) {
        card.appendChild(
          el("p", undefined, problem ? "Not known." : "Loading…"),
        );
        return;
      }
      card.appendChild(
        el(
          "p",
          undefined,
          `${shift.bookings ?? "Unknown"} bookings. ${shift.revision ? `Handover ${shift.revision} is saved.` : "Not handed over yet."}`,
        ),
      );
      const parts = el("ul", "dc-cen-list");
      for (const [name, found] of [
        ["Stations", shift.stations],
        ["Kits", shift.kits],
        ["Staff at the last handover", shift.staff],
      ] as const) {
        const item = el(
          "li",
          undefined,
          `${name}: ${found.have ?? "unknown"} of ${found.need ?? "unknown"}`,
        );
        mark(item, "resource", `${name.split(" ")[0]}/${found.status}`);
        parts.appendChild(item);
      }
      card.appendChild(parts);

      if (editable) {
        const count = el("div", "dc-cen-row");
        for (const [text, name] of [
          ["Staff present", "present"],
          ["Staff needed", "needed"],
        ] as const)
          count.appendChild(
            input(
              text,
              name,
              staff[name],
              (value) => {
                staff[name] = value;
              },
              { disabled: busy, changed: render },
            ),
          );
        card.appendChild(count);
      }
      if (editable)
        card.appendChild(
          el(
            "p",
            "dc-cen-small",
            `Your person ID is ${operations.me}. Give it to a colleague who names you as an owner.`,
          ),
        );
      const owned = new Set(
        shift.tasks.filter((t) => t.kind === "gap").map((t) => t.reason),
      );
      for (const gap of gaps) {
        const item = el("div", "dc-cen-item");
        const lacking = !owned.has(gap);
        mark(item, "gap", `${gap}/${lacking ? "unowned" : "owned"}`);
        item.appendChild(el("strong", undefined, GAPS[gap]));
        if (lacking) {
          item.appendChild(el("p", "dc-cen-bad-text", "Nobody owns this yet."));
          if (editable) {
            const held = owners.get(gap) ?? { owner: "", due: "" };
            owners.set(gap, held);
            item.appendChild(ownerFields(gap, held, busy));
          }
        }
        card.appendChild(item);
      }
      if (editable)
        card.appendChild(
          button(
            "Hand over",
            "save-shift",
            "true",
            () => saveShift(shift),
            busy,
          ),
        );

      card.appendChild(el("h3", undefined, "Open tasks"));
      if (shift.tasks.length === 0)
        card.appendChild(el("p", undefined, "No open tasks."));
      shift.tasks.forEach((task, n) => {
        const item = el("div", "dc-cen-item");
        mark(item, "task", task.task_id);
        item.appendChild(
          el(
            "strong",
            undefined,
            task.kind === "gap"
              ? (GAPS[task.reason as Gap] ?? fromCode(task.reason))
              : fromCode(task.reason),
          ),
        );
        item.appendChild(
          el(
            "p",
            undefined,
            `Owner ${task.owner_id}, due ${clock(task.due_at)}${late[n] ? " (overdue)" : ""}.`,
          ),
        );
        const may =
          task.kind !== "gap" &&
          can(
            task.kind === "clinical"
              ? "handover.close_clinical"
              : "handover.close",
          );
        if (may) {
          item.appendChild(
            input(
              "What was done",
              `outcome-${task.task_id}`,
              outcomes.get(task.task_id) ?? "",
              (value) => outcomes.set(task.task_id, value),
              { disabled: busy },
            ),
          );
          item.appendChild(
            button(
              "Close task",
              "close-task",
              task.task_id,
              () => {
                const outcome = toCode(outcomes.get(task.task_id) ?? "");
                if (!outcome) {
                  invalid("shift", "Enter what was done.");
                  return;
                }
                const body = { closed_at: iso(), outcome };
                void submit("shift", async (key) => {
                  await operations.closeHandoverTask({
                    task_id: task.task_id,
                    key,
                    body,
                  });
                  return "The task is closed.";
                });
              },
              busy,
            ),
          );
        }
        card.appendChild(item);
      });
    });
  }
  function saveShift(shift: ShiftReadiness): void {
    if (!fresh()) {
      invalid("shift", "This page is out of date. Wait until it is connected.");
      return;
    }
    const owned = new Set(
      shift.tasks.filter((t) => t.kind === "gap").map((t) => t.reason),
    );
    const lacking = missing(shift).filter((gap) => !owned.has(gap));
    const tasks = [];
    for (const gap of lacking) {
      const held = owners.get(gap);
      if (!held?.owner || !held.due) {
        invalid(
          "shift",
          "Everything that is missing needs an owner and a due time.",
        );
        return;
      }
      tasks.push({
        kind: "gap" as const,
        reason: gap,
        owner_id: held.owner,
        due_at: new Date(held.due).toISOString(),
      });
    }
    const counted = !missing(shift).includes("staff_unknown");
    const target = { service_date: day.date, shift_code: day.shift };
    const body = {
      checked_at: iso(),
      previous_revision: shift.revision,
      recipe_id: day.recipe || shift.recipe_id,
      staff: counted
        ? { present: Number(staff.present), needed: Number(staff.needed) }
        : null,
      tasks,
    };
    void submit("shift", async (key) => {
      await operations.recordShiftCheck({ ...target, key, body });
      owners.clear();
      return "Handed over.";
    });
  }

  function render(): void {
    if (disposed) return;
    drawBanner();
    drawStations();
    drawLoops();
    drawReading();
    drawFaults();
    drawShift();
    const age = seen ? Math.max(0, Math.round((now() - seen.at) / 1000)) : null;
    ageLine.textContent = age === null ? "" : `Last look ${age} s ago.`;
  }

  root.replaceChildren();
  root.appendChild(style);
  root.appendChild(view);
  const ageLine = el("p", "dc-cen-small");
  mark(ageLine, "age");
  for (const [name, action] of [
    ["banner", null],
    ["stations", "station.read"],
    ["loops", "loop.read"],
    ["reading", "reading.record"],
    ["faults", "fault.read"],
    ["shift", "handover.read"],
  ] as const) {
    if (action && !can(action)) continue;
    const card = el("section", action ? "dc-cen-card" : undefined);
    parts.set(name, [card, keepFocus(card)]);
    view.appendChild(card);
    if (!action) view.appendChild(ageLine);
  }
  const stopLooking = every(LOOK_EVERY, () => void look());
  const stopTicking = every(1000, render);
  render();
  void look();
  if (can("handover.record") && can("session.record_use"))
    void operations.readKits().then(
      (found) => {
        if (disposed) return;
        kits = found.kits;
        render();
      },
      () => {}, // Without the list, the last chosen kit stays.
    );

  return () => {
    if (disposed) return;
    disposed = true;
    stopLooking();
    stopTicking();
    controller.abort();
    root.replaceChildren();
  };
}
