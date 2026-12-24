import { createWork } from "../shell/work.js";
import { fromCode } from "../shell/words.js";
import type { Tablet } from "./tablet.ts";
import type { EntryBody, Seen, TabletView } from "./types.ts";

const REASONS: Record<string, string> = {
  device_revoked: "a manager had stopped this tablet",
  no_cover: "you did not have this role here at that time",
  clock_ahead: "the clock of this tablet was ahead",
  other_person: "somebody else was signed in",
};
const clock = (value: string) => new Date(value).toLocaleString();

export function describe(body: EntryBody): string {
  return body.kind === "reading"
    ? `Reading ${body.request.value} ${body.request.unit}, meter ${body.request.meter_id}, ${clock(body.request.captured_at)}`
    : `Dialyzer ${body.request.serial}, session ${body.session_id}, ${clock(body.request.occurred_at)}`;
}
export function outcome({ status, reason }: Seen): string {
  if (status === "contested")
    return "Received. It contradicts another entry, so a review is open.";
  if (status === "quarantined")
    return `Received, but it does not count, because ${REASONS[reason ?? ""] ?? `it was refused (${fromCode(reason || "unknown").toLowerCase()})`}. Tell your manager.`;
  return "The server could not keep it. Write it down and enter it again.";
}

export type StripOptions = {
  tablet: Tablet;
  // Only a manager may set a tablet up.
  canSetUp: boolean;
  me: string;
};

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
  work.add("tablet", "dc-work-card");

  function render(): void {
    if (!work.closed()) draw(tablet.view());
  }
  function draw(view: TabletView): void {
    part("tablet", view, (card) => {
      const { waiting, attention } = view;
      const say = (name: string, text: string, bad = false) => {
        const node = el("p", `dc-work-note${bad ? " dc-work-bad" : ""}`, text);
        node.setAttribute("role", bad ? "alert" : "status");
        mark(node, "tablet", name);
        card.appendChild(node);
      };
      work.result(card, "tablet");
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
      if (view.unreadable)
        say(
          "unreadable",
          `${view.unreadable} saved on this tablet cannot be read. Tell your manager. Check your paper notes.`,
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
          `${waiting.length} saved on this tablet only. Nobody else can see ${waiting.length === 1 ? "it" : "them"} yet. ${view.reached ? "Sending." : "No connection."} Stay signed in until it is sent.`,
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
    });
  }
  render();
  return { render, close: work.close };
}
