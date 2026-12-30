import { createWork } from "../shell/work.js";
import { fromCode } from "../shell/words.js";
import type { Tablet } from "./tablet.ts";
import type { EntryBody, Seen, TabletView } from "./types.ts";

const REASONS: Record<string, string> = {
  no_cover: "you did not have this role here at that time",
  clock_ahead: "the clock of this tablet was ahead",
  other_person: "somebody else was signed in",
};
const clock = (value: string) => new Date(value).toLocaleString();

const HOUR = 3_600_000;
export const TELL_AFTER = 24 * HOUR;
export const PAPER_AFTER = 60 * HOUR;
const LITTLE = 50 * 1024 * 1024;

export function describe(body: EntryBody): string {
  if (body.kind === "paper")
    return `Treatment from sheet ${body.request.paper_ref}, session ${body.session_id}, ${clock(body.request.started_at)} to ${clock(body.request.ended_at)}`;
  if (body.kind === "finish")
    return `End of session ${body.session_id} (${body.request.outcome}), ${clock(body.request.occurred_at)}`;
  return body.kind === "reading"
    ? `Reading ${body.request.value} ${body.request.unit}, meter ${body.request.meter_id}, ${clock(body.request.captured_at)}`
    : `Dialyzer ${body.request.serial}, session ${body.session_id}, ${clock(body.request.occurred_at)}`;
}
export function outcome({ status, reason }: Seen): string {
  if (status === "contested")
    return "Received. It contradicts another entry, so a review is open.";
  if (status === "refused")
    return `The server refused it (${fromCode(reason || "unknown").toLowerCase()}). Check the session, and enter it again if it is still missing.`;
  if (status === "quarantined" && reason === "device_revoked")
    return "It came after a manager had stopped this tablet, so this copy does not count. It can have arrived before that. Look on another device first. Enter it there only if it is missing.";
  if (status === "quarantined")
    return `Received, but it does not count, because ${REASONS[reason ?? ""] ?? `it was refused (${fromCode(reason || "unknown").toLowerCase()})`}. Tell your manager.`;
  if (status === "stopped")
    return "A manager stopped this tablet, so nobody here knows whether it arrived. Look on another device first. Enter it there only if it is missing.";
  return "The server could not keep it. Write it down and enter it again.";
}

export type StripOptions = {
  tablet: Tablet;
  // Only a manager may set a tablet up.
  canSetUp: boolean;
  me: string;
  // Opens the scan of one running session. Absent for people who do not scan.
  openScan?: (session: TabletView["running"][number]) => void;
  now?: () => number;
};
/** Short enough to write on the back of the tablet. */
export const tabletCode = (device_id: string): string =>
  device_id.slice(0, 8).toUpperCase();

/** Shows on every screen what only this tablet knows. */
export function mountStrip(root: HTMLElement, options: StripOptions) {
  const { tablet } = options;
  const work = createWork(root, {
    render,
    look: async () => render(),
    refusals: { already_enrolled: "This tablet is already set up." },
    me: options.me,
  });
  const { el, mark, button, part } = work;
  const now = options.now ?? Date.now;
  work.add("tablet", "dc-work-card");

  function render(): void {
    if (!work.closed()) draw(tablet.view());
  }
  function draw(view: TabletView): void {
    // The oldest thing here tells how long the server has been silent.
    const waited = view.since ? now() - Date.parse(view.since) : 0;
    const silent = view.reached
      ? waited
      : Math.max(waited, view.copied ? now() - Date.parse(view.copied) : 0);
    const level = silent >= PAPER_AFTER ? 2 : silent >= TELL_AFTER ? 1 : 0;
    part("tablet", [view, level], (card) => {
      const { waiting, attention } = view;
      const say = (name: string, text: string, bad = false) => {
        const node = el("p", `dc-work-note${bad ? " dc-work-bad" : ""}`, text);
        node.setAttribute("role", bad ? "alert" : "status");
        mark(node, "tablet", name);
        card.appendChild(node);
      };
      work.result(card, "tablet");
      if (view.unreadable)
        say(
          "unreadable",
          `${view.unreadable} saved on this tablet cannot be read. Tell your manager. Check your paper notes. A water reading can be among them, so no session starts and no loop is released from this tablet.`,
          true,
        );
      if (view.unreadable && options.canSetUp)
        card.appendChild(
          button(
            "All meters were read again and the paper notes entered. Remove what cannot be read",
            "forget-unreadable",
            "true",
            () => void tablet.forgetUnreadable(),
          ),
        );
      if (view.unsaved)
        say(
          "unsaved",
          "A water reading could not be saved on this tablet, and the server may not have it. No session starts and no loop is released from this tablet until it is saved. Keep this page open, because it tries again. If the value was above the limit, follow the procedure for unsafe water now.",
          true,
        );
      if (view.unsaved && options.canSetUp)
        card.appendChild(
          button(
            "The meter was read again and entered. Go on without this reading",
            "forget-unsaved",
            "true",
            () => tablet.forgetUnsaved(),
          ),
        );
      if (!view.enrolled) {
        say(
          "absent",
          "This tablet cannot save entries without a connection. Use paper if the connection is lost.",
        );
        if (options.canSetUp)
          card.appendChild(
            button(
              "Set this tablet up for offline entries",
              "set-up",
              "true",
              () =>
                void work.submit("tablet", async () => {
                  await tablet.setUp();
                  return "This tablet can now save readings and dialyzer uses.";
                }),
              work.busy("tablet"),
            ),
          );
        return;
      }
      if (view.stopped)
        say(
          "stopped",
          "A manager stopped this tablet. It saves nothing new, and what it still sends does not count. Work on another tablet or on paper.",
          true,
        );
      if (level === 2)
        say(
          "very-late",
          "This tablet has had no contact for more than 60 hours. Write everything on numbered paper sheets from now on. The lists for work without a connection disappear after 72 hours. What is saved here stays here.",
          true,
        );
      else if (level === 1)
        say(
          "late",
          "This tablet has had no contact for more than 24 hours. Call the regional duty lead now.",
          true,
        );
      if (view.free != null && view.free < LITTLE)
        say(
          "full",
          `This tablet has only ${Math.floor(view.free / 1024 / 1024)} MB left. Nothing is deleted, but new entries may not fit. Use paper, and call the regional duty lead.`,
          true,
        );
      if (view.refused)
        say(
          "refused",
          `The server does not accept entries from this tablet (${view.refused}). They stay here. Sign in again, or tell your manager.`,
          true,
        );
      if (waiting.length) {
        say(
          "waiting",
          `${waiting.length} saved on this tablet only, as far as it knows. The server may not have ${waiting.length === 1 ? "it" : "them"} yet. ${view.reached ? "Sending." : "No connection."} Stay signed in until it is sent.`,
          true,
        );
        const list = el("ul", "dc-work-list");
        for (const entry of waiting) {
          const item = el("li", "dc-work-item", describe(entry.body));
          mark(item, "unsent", entry.event_id);
          list.appendChild(item);
        }
        card.appendChild(list);
        card.appendChild(
          button("Send now", "send-now", "true", () => void tablet.send(true)),
        );
      } else say("ready", "Nothing of yours is waiting on this tablet.");
      if (options.openScan && !view.reached) {
        if (!view.copied)
          say(
            "no-copy",
            "This tablet has no list for scanning. Use paper until the connection is back.",
          );
        else {
          say(
            "copy",
            `You can scan against the list of ${clock(view.copied)}. Others may have used a dialyzer since then. Check the patient, the label and the expiry date by eye.${view.complete ? "" : " The list is not complete."}`,
          );
          for (const session of view.running)
            card.appendChild(
              button(
                `Scan for ${session.source_booking_id}, patient ${session.patient_ref}`,
                "scan-offline",
                session.source_booking_id,
                () => options.openScan!(session),
              ),
            );
        }
      }
      if (view.others)
        say(
          "others",
          `${view.others} from other people ${view.others === 1 ? "waits" : "wait"} here until they sign in on this tablet.${view.otherReadings ? " Readings are among them, so read the meters again now." : ""}`,
          view.otherReadings > 0,
        );
      for (const entry of attention) {
        const item = el("div", "dc-work-item");
        mark(item, "attention", entry.event_id);
        item.appendChild(el("strong", undefined, describe(entry.body)));
        item.appendChild(el("p", undefined, outcome(entry)));
        if (entry.body.kind === "reading" && entry.status !== "contested")
          item.appendChild(
            el(
              "p",
              undefined,
              "Read the meter again first. Until you have dealt with this, no session starts and no loop is released from this tablet.",
            ),
          );
        item.appendChild(
          button(
            "I have dealt with this",
            "dismiss",
            entry.event_id,
            () => void tablet.dismiss(entry.event_id),
          ),
        );
        card.appendChild(item);
      }
      if (view.device_id) {
        const code = el(
          "p",
          "dc-work-small",
          `Tablet ${tabletCode(view.device_id)}${view.free != null ? ` · ${Math.floor(view.free / 1024 / 1024).toLocaleString()} MB free` : ""}`,
        );
        mark(code, "tablet-code", tabletCode(view.device_id));
        card.appendChild(code);
      }
    });
  }
  render();
  return { render, close: work.close };
}
