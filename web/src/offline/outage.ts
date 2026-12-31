import { createWork } from "../shell/work.js";
import { above, createTyped } from "../shell/typed.js";
import { toCode } from "../shell/words.js";
import type { Tablet } from "./tablet.ts";
import type { EntryBody, TabletView } from "./types.ts";
import { NO_ROOM, sameReading, type UnsavedList } from "./unsaved.js";

export type OutageOptions = {
  tablet: Tablet;
  can: (action: string) => boolean;
  me: string;
  now?: () => number;
  // For a reading that the tablet cannot store. It belongs to this person and centre,
  // also if the screen was locked before the storage answered.
  unsaved?: UnsavedList;
  createIdempotencyKey?: () => string;
};
type Choice = [string, string];
const PICK: Choice = ["", "Choose"];
const NUMBER = /^[0-9]{1,12}(\.[0-9]{1,6})?$/;
const REASON = /^[a-z][a-z0-9_]{0,63}$/;
const SHEET = /^[A-Za-z0-9][A-Za-z0-9/_.-]{0,63}$/;

/**
 * What the care team can record while nobody answers. There is no start here:
 * without the server, nobody knows whether the water is released.
 */
export function mountOutage(root: HTMLElement, options: OutageOptions) {
  const { tablet, can } = options;
  const now = options.now ?? Date.now;
  const work = createWork(root, {
    render,
    look: async () => render(),
    refusals: {
      no_room:
        "This browser has no room to keep this reading if it gets lost, so nobody has it. Use another tablet or paper. If the value is above the limit, follow the procedure for unsafe water now.",
      settled_meanwhile:
        "Somebody settled this reading in the meantime, so it was not sent again. Read the meter again.",
      entry_refused:
        "The server got this reading before, and it did not count. See why above, and read the meter again.",
      not_set_up: "This tablet is not set up for this. Use paper.",
      storage: "This tablet could not save it. Use paper.",
      store_unread:
        "This tablet cannot read all that it saved, so nobody can see if a dialyzer was used after this end. Use paper, and tell your manager.",
      use_after_end:
        "A dialyzer that is saved on this tablet was used after this end. Compare both times, and enter when the treatment really ended.",
    },
    me: options.me,
    createIdempotencyKey: options.createIdempotencyKey,
  });
  const { el, mark, button, input, choice, part } = work;
  work.add("outage", "dc-work-card");
  if (can("reading.record")) work.add("outage-reading", "dc-work-card");
  if (can("session.terminate")) work.add("outage-finish", "dc-work-card");
  if (can("session.start") && can("session.terminate"))
    work.add("outage-paper", "dc-work-card");
  const reading = { meter: "", value: "" };
  // Those that could not be saved. The same reading keeps its key, because it is also
  // sent on its own.
  let failed: { key: string; body: EntryBody }[] = [];
  // Whether or not the last reading could be saved.
  let unsafe = "";
  const typed = createTyped(now, () =>
    (tablet.view().meters ?? []).flatMap(
      ({ last_hold_id }) => last_hold_id ?? [],
    ),
  );
  const finish = { session: "", outcome: "completed", reason: "", at: "" };
  const paper = {
    session: "",
    station: "",
    sheet: "",
    from: "",
    to: "",
    outcome: "completed",
    reason: "",
  };

  // `saved` empties the form. Until then it is locked, and keeps what was entered.
  const keep = (
    name: string,
    given: EntryBody,
    text: string,
    saved: () => void,
  ): void =>
    void work.submit(name, async (fresh) => {
      const reading = given.kind === "reading" ? given.request : null;
      const again =
        reading &&
        failed.find(
          (one) =>
            one.body.kind === "reading" &&
            sameReading(one.body.request, reading),
        );
      // Exactly as it was, because the server compares the content under a key.
      const { key, body } = again || { key: fresh, body: given };
      const notKept = (code: string) => {
        if (body.kind === "reading") {
          if (!again) failed.push({ key, body });
          options.unsaved?.failed(body.request, true);
        }
        return { status: 409, detail: { code } };
      };
      if (body.kind === "reading" && options.unsaved?.gone(body.request)) {
        failed = failed.filter((one) => one.key !== key);
        throw { status: 409, detail: { code: "settled_meanwhile" } };
      }
      // The store of this tablet can fail, and then this page can be closed.
      if (
        body.kind === "reading" &&
        options.unsaved &&
        !options.unsaved.begin(key, body.request, true)
      )
        throw { status: 409, detail: { code: "no_room" } };
      let stored: boolean;
      try {
        stored = await tablet.save(
          key,
          body,
          undefined,
          undefined,
          body.kind === "reading" && options.unsaved
            ? () => options.unsaved!.renew(body.request)
            : undefined,
        );
      } catch (error) {
        const { code } =
          (error as { detail?: { code?: string } } | null)?.detail ?? {};
        if (code === "entry_refused") {
          failed = failed.filter((one) => one.key !== key);
          if (body.kind === "reading") options.unsaved?.settled(body.request);
          // Entered once more, the same reading would only have another number.
          saved();
        }
        if (
          code === "use_after_end" ||
          code === "store_unread" ||
          code === "entry_refused"
        )
          throw error;
        throw notKept("storage");
      }
      if (!stored) throw notKept("not_set_up");
      if (body.kind === "reading") {
        failed = failed.filter((one) => one.key !== key);
        options.unsaved?.settled(body.request);
      }
      saved();
      return `${text} It was saved on this tablet, and is sent when the server answers.`;
    });
  const nameOf = (one: { kind: string; unit: string; meter_id: string }) =>
    `${one.kind}, ${one.unit}, ${one.meter_id.slice(-8)}`;
  const time = (value: string): string | null => {
    const at = work.moment(value);
    return at && Date.parse(at) <= now() ? at : null;
  };

  function saveReading(view: TabletView): void {
    if (work.busy("outage-reading")) return;
    const meter = view.meters?.find((one) => one.meter_id === reading.meter);
    if (!meter || !NUMBER.test(reading.value.trim())) {
      work.invalid("outage-reading", "Choose the meter and enter its value.");
      return;
    }
    const value = reading.value.trim();
    // The limit is only a warning here. The server judges the reading.
    unsafe =
      meter.maximum != null && above(value, meter.maximum)
        ? `${nameOf(meter)}: ${value} ${meter.unit} is above the limit of ${meter.maximum} ${meter.unit}. Follow the procedure for unsafe water now.`
        : "";
    const request = {
      meter_id: meter.meter_id,
      value,
      unit: meter.unit,
      ...typed.of(value, meter.meter_id),
    };
    keep(
      "outage-reading",
      { kind: "reading", request },
      `Reading ${value} ${meter.unit} of ${nameOf(meter)}.`,
      () => {
        reading.value = "";
        typed.note("");
      },
    );
  }
  function saveFinish(view: TabletView): void {
    if (work.busy("outage-finish")) return;
    const session = view.open?.find((o) => o.session_id === finish.session);
    const at = time(finish.at);
    const reason = toCode(finish.reason);
    const short = finish.outcome === "shortened";
    if (!session || !at || (short && !REASON.test(reason))) {
      work.invalid(
        "outage-finish",
        "Choose the session and enter when it ended. A shortened session needs a reason.",
      );
      return;
    }
    keep(
      "outage-finish",
      {
        kind: "finish",
        session_id: session.session_id,
        version: session.version,
        request: {
          occurred_at: at,
          outcome: short ? "shortened" : "completed",
          reason: short ? reason : null,
        },
      },
      `End of ${session.source_booking_id}.`,
      () => {
        finish.session = finish.at = finish.reason = "";
      },
    );
  }
  function savePaper(view: TabletView): void {
    if (work.busy("outage-paper")) return;
    const booked = view.booked?.find((o) => o.session_id === paper.session);
    const [from, to] = [time(paper.from), time(paper.to)];
    const reason = toCode(paper.reason);
    const short = paper.outcome === "shortened";
    if (
      !booked ||
      !view.stations?.includes(paper.station) ||
      !SHEET.test(paper.sheet.trim()) ||
      !from ||
      !to ||
      from >= to ||
      (short && !REASON.test(reason))
    ) {
      work.invalid(
        "outage-paper",
        "Enter the session, the station, the sheet number and both times. The treatment has to be over. A shortened one needs a reason.",
      );
      return;
    }
    const body: EntryBody = {
      kind: "paper",
      session_id: booked.session_id,
      request: {
        paper_ref: paper.sheet.trim().toUpperCase(),
        station_id: paper.station,
        started_at: from,
        ended_at: to,
        outcome: short ? "shortened" : "completed",
        reason: short ? reason : null,
      },
    };
    keep(
      "outage-paper",
      body,
      `Treatment of ${booked.source_booking_id}. Keep the sheet, because a manager compares it.`,
      () => {
        Object.assign(paper, {
          session: "",
          sheet: "",
          from: "",
          to: "",
          reason: "",
          outcome: "completed",
        });
      },
    );
  }

  const outcomes: Choice[] = [
    ["completed", "Completed"],
    ["shortened", "Shortened"],
  ];
  const when = { type: "datetime-local" };

  const emptyValue = (card: HTMLElement): void => {
    reading.value = "";
    const node = card.querySelector<HTMLInputElement>(
      "[data-field-outage-value]",
    );
    if (node) node.value = "";
  };
  const lock = (card: HTMLElement, name: string): void => {
    for (const kind of ["input", "select"] as const)
      card.querySelectorAll(kind).forEach((node) => {
        node.disabled = work.busy(name);
      });
  };
  function render(): void {
    if (work.closed()) return;
    const view = tablet.view();
    const shown = view.enrolled === true && !view.reached && !view.stopped;
    part("outage", shown, (card) => {
      if (!shown) return;
      card.appendChild(el("h2", undefined, "Work without a connection"));
      const note = el(
        "p",
        "dc-work-note dc-work-bad",
        "Start no treatment here. Without a connection nobody can confirm that the water is released. Follow your downtime procedure, and use numbered paper sheets.",
      );
      note.setAttribute("role", "alert");
      mark(note, "no-start");
      card.appendChild(note);
    });
    // Another refresh must not wipe a form, so each one names what it depends on.
    const noRoom = !!options.unsaved?.noRoom();
    part(
      "outage-reading",
      [shown, shown && view.meters, unsafe, noRoom],
      (card) => {
        if (!shown) return;
        card.appendChild(el("h3", undefined, "Meter reading"));
        if (unsafe) {
          const note = el("p", "dc-work-note dc-work-bad", unsafe);
          note.setAttribute("role", "alert");
          mark(note, "unsafe-water");
          card.appendChild(note);
        }
        work.result(card, "outage-reading");
        if (noRoom) {
          card.appendChild(el("p", "dc-work-note dc-work-bad", NO_ROOM));
          return;
        }
        card.appendChild(
          choice(
            "Meter",
            "outage-meter",
            reading.meter,
            [
              PICK,
              ...(view.meters ?? []).map(
                (one): Choice => [one.meter_id, nameOf(one)],
              ),
            ],
            (value) => {
              reading.meter = value;
              if (typed.moved(value)) emptyValue(card);
            },
          ),
        );
        card.appendChild(
          input("Value as shown", "outage-value", reading.value, (value) => {
            typed.note(value, reading.meter);
            reading.value = value;
          }),
        );
        card.appendChild(
          button(
            "Save the reading",
            "outage-reading",
            "true",
            () => saveReading(tablet.view()),
            work.busy("outage-reading"),
          ),
        );
        lock(card, "outage-reading");
      },
    );
    part("outage-finish", [shown, shown && view.open], (card) => {
      if (!shown) return;
      card.appendChild(el("h3", undefined, "End a running session"));
      work.result(card, "outage-finish");
      card.appendChild(
        choice(
          "Session",
          "outage-session",
          finish.session,
          [
            PICK,
            ...(view.open ?? []).map(
              (one): Choice => [
                one.session_id,
                `${one.source_booking_id}, patient ${one.patient_ref}`,
              ],
            ),
          ],
          (value) => (finish.session = value),
        ),
      );
      card.appendChild(
        input(
          "Ended at",
          "outage-ended",
          finish.at,
          (v) => (finish.at = v),
          when,
        ),
      );
      card.appendChild(
        choice(
          "Outcome",
          "outage-outcome",
          finish.outcome,
          outcomes,
          (value) => {
            finish.outcome = value;
          },
        ),
      );
      card.appendChild(
        input(
          "Reason, if shortened",
          "outage-reason",
          finish.reason,
          (value) => {
            finish.reason = value;
          },
          { code: true },
        ),
      );
      card.appendChild(
        button(
          "Save the end",
          "outage-finish",
          "true",
          () => saveFinish(tablet.view()),
          work.busy("outage-finish"),
        ),
      );
      lock(card, "outage-finish");
    });
    part(
      "outage-paper",
      [shown, shown && view.booked, shown && view.stations],
      (card) => {
        if (!shown) return;
        card.appendChild(el("h3", undefined, "Enter a finished paper sheet"));
        work.result(card, "outage-paper");
        card.appendChild(
          choice(
            "Booked session",
            "paper-session",
            paper.session,
            [
              PICK,
              ...(view.booked ?? []).map(
                (one): Choice => [
                  one.session_id,
                  `${one.service_date} ${one.shift_code}, ${one.source_booking_id}, patient ${one.patient_ref}`,
                ],
              ),
            ],
            (value) => (paper.session = value),
          ),
        );
        card.appendChild(
          choice(
            "Station",
            "paper-station",
            paper.station,
            [PICK, ...(view.stations ?? []).map((id): Choice => [id, id])],
            (value) => (paper.station = value),
          ),
        );
        card.appendChild(
          input("Sheet number", "paper-sheet", paper.sheet, (value) => {
            paper.sheet = value;
          }),
        );
        card.appendChild(
          input(
            "Started at",
            "paper-from",
            paper.from,
            (v) => (paper.from = v),
            when,
          ),
        );
        card.appendChild(
          input("Ended at", "paper-to", paper.to, (v) => (paper.to = v), when),
        );
        card.appendChild(
          choice(
            "Outcome",
            "paper-outcome",
            paper.outcome,
            outcomes,
            (value) => {
              paper.outcome = value;
            },
          ),
        );
        card.appendChild(
          input(
            "Reason, if shortened",
            "paper-reason",
            paper.reason,
            (value) => {
              paper.reason = value;
            },
            { code: true },
          ),
        );
        card.appendChild(
          button(
            "Save the sheet",
            "outage-paper",
            "true",
            () => savePaper(tablet.view()),
            work.busy("outage-paper"),
          ),
        );
        lock(card, "outage-paper");
      },
    );
  }
  render();
  return { render, close: work.close };
}
