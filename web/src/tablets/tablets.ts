import type {
  DeviceList,
  Quarantine,
  RevokeRequest,
} from "../generated/client.ts";
import { tabletCode } from "../offline/strip.js";
import { createWork } from "../shell/work.js";
import { fromCode, refusal, toCode } from "../shell/words.js";

export type TabletsOperations = {
  me: string;
  listDevices: () => Promise<DeviceList>;
  readQuarantine: () => Promise<Quarantine>;
  revokeDevice: (input: {
    device_id: string;
    key: string;
    body: RevokeRequest;
  }) => Promise<unknown>;
  createIdempotencyKey?: () => string;
  now?: () => number;
};

const WHY: Record<string, string> = {
  device_revoked: "the tablet had been stopped",
  no_cover: "the person did not have this role here at that time",
  clock_ahead: "the clock of the tablet was ahead",
  other_person: "somebody else was signed in",
};
const clock = (value: string) => new Date(value).toLocaleString();

/** For a manager: which tablets may save entries, and what did not count. */
export function mountTablets(
  root: HTMLElement,
  operations: TabletsOperations,
): () => void {
  let seen: { devices: DeviceList; kept: Quarantine } | null = null;
  let trouble: string | null = null;
  // The tablet that is about to be stopped, and why.
  let chosen: string | null = null;
  let reason = "";
  let latest = 0;
  const work = createWork(root, {
    render,
    look,
    refusals: { already_revoked: "This tablet was stopped before." },
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
  });
  const { el, mark, button, part } = work;
  for (const name of ["devices", "kept"]) work.add(name, "dc-work-card");

  async function look(): Promise<void> {
    const mine = ++latest;
    try {
      const [devices, kept] = await Promise.all([
        operations.listDevices(),
        operations.readQuarantine(),
      ]);
      if (work.closed() || mine !== latest) return;
      seen = { devices, kept };
      trouble = null;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      trouble = refusal(error) ?? "No answer. This list may be out of date.";
    }
    render();
  }

  function render(): void {
    if (work.closed()) return;
    const busy = work.busy("devices");
    part("devices", [seen?.devices, trouble, chosen, busy], (card) => {
      card.appendChild(el("h2", undefined, "Tablets that save entries"));
      if (trouble) {
        const node = el("p", "dc-work-note dc-work-bad", trouble);
        node.setAttribute("role", "alert");
        mark(node, "trouble");
        card.appendChild(node);
      }
      card.appendChild(
        button("Look again", "look", "true", () => void look(), busy),
      );
      work.result(card, "devices");
      if (!seen) return;
      if (!seen.devices.devices.length)
        card.appendChild(
          el(
            "p",
            undefined,
            "None yet. Sign in on a tablet and set it up there.",
          ),
        );
      for (const device of seen.devices.devices) {
        const item = el("div", "dc-work-item");
        const code = tabletCode(device.device_id);
        mark(item, "device", `${code}/${device.revoked_at ? "stopped" : "on"}`);
        item.appendChild(el("strong", undefined, `Tablet ${code}`));
        item.appendChild(
          el(
            "p",
            undefined,
            `Set up ${clock(device.enrolled_at)}. ${device.last_received_at ? `Last entry received ${clock(device.last_received_at)}` : "No entry received yet"}. ${device.quarantined ? `${device.quarantined} did not count.` : ""}`,
          ),
        );
        if (device.revoked_at)
          item.appendChild(
            el(
              "p",
              "dc-work-bad-text",
              `Stopped ${clock(device.revoked_at)}. It cannot be used for this again.`,
            ),
          );
        else if (chosen !== device.device_id)
          item.appendChild(
            button(
              `Stop tablet ${code}`,
              "choose",
              code,
              () => {
                chosen = device.device_id;
                reason = "";
                render();
              },
              busy,
            ),
          );
        else stopForm(item, device.device_id, code, busy);
        card.appendChild(item);
      }
      if (seen.devices.more)
        card.appendChild(
          el("p", undefined, "There are older tablets that are not shown."),
        );
    });

    part("kept", seen?.kept, (card) => {
      if (!seen) return;
      const { kept } = seen;
      card.appendChild(el("h2", undefined, "Entries that did not count"));
      card.appendChild(
        el(
          "p",
          undefined,
          kept.total
            ? `${kept.total} in all. Compare them with the paper notes and enter what is missing.`
            : "None.",
        ),
      );
      for (const event of kept.events) {
        const item = el("div", "dc-work-item");
        mark(item, "kept", `${event.kind}/${event.reason}`);
        item.appendChild(
          el(
            "strong",
            undefined,
            `${fromCode(event.kind)}, ${clock(event.occurred_at)}`,
          ),
        );
        item.appendChild(
          el(
            "p",
            undefined,
            `Tablet ${tabletCode(event.device_id)}, by ${event.recorded_by}. Reason: ${WHY[event.reason] ?? fromCode(event.reason).toLowerCase()}.`,
          ),
        );
        card.appendChild(item);
      }
    });
  }

  function stopForm(
    item: HTMLElement,
    device_id: string,
    code: string,
    busy: boolean,
  ): void {
    item.appendChild(
      el(
        "p",
        "dc-work-bad-text",
        "This is final. Entries that wait on the tablet will not count. If you have the tablet, let their authors sign in and send them first.",
      ),
    );
    item.appendChild(
      work.input(
        "Reason, for example lost or stolen",
        "stop-reason",
        reason,
        (value) => (reason = value),
        { disabled: busy, code: true },
      ),
    );
    const row = el("div", "dc-work-row");
    row.appendChild(
      button(
        `Stop tablet ${code} for good`,
        "stop",
        code,
        () => {
          const given = toCode(reason);
          if (!given) {
            work.invalid("devices", "Enter a reason.");
            return;
          }
          const body = {
            occurred_at: new Date((operations.now ?? Date.now)()).toISOString(),
            reason: given,
          };
          void work.submit("devices", async (key) => {
            await operations.revokeDevice({ device_id, key, body });
            chosen = null;
            return `Tablet ${code} is stopped. It loses its list for scanning when it next has a connection.`;
          });
        },
        busy,
      ),
    );
    row.appendChild(
      button(
        "Keep it",
        "keep",
        code,
        () => {
          chosen = null;
          render();
        },
        busy,
      ),
    );
    item.appendChild(row);
  }

  render();
  void look();
  return work.close;
}
