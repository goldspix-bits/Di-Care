import type {
  BotReply,
  PhotoList,
  PhotoReading,
  PhotoResult,
  PhotoReviewRequest,
  ReadingRequest,
  SessionView,
} from "../generated/client.ts";
import { createWork } from "../shell/work.js";
import { refusal } from "../shell/words.js";

type Kind = "label" | "meter";
export type PhotoOperations = {
  me: string;
  can: (action: string) => boolean;
  read: () => Promise<PhotoList>;
  // Sessions of today that run now.
  running: () => Promise<SessionView[]>;
  propose: (input: {
    key: string;
    kind: Kind;
    occurred_at: string;
    body: Blob;
  }) => Promise<PhotoResult>;
  review: (input: {
    key: string;
    photo_id: string;
    body: PhotoReviewRequest;
  }) => Promise<unknown>;
  record: (input: { key: string; body: ReadingRequest }) => Promise<unknown>;
  // The test phone writes to the bot. Only with a stand-in.
  message: (input: {
    message_id: string;
    sent_at: string;
    sender: string;
    body: Blob;
  }) => Promise<BotReply>;
  openScan: (session: SessionView, serial: string) => void;
  createIdempotencyKey?: () => string;
  now?: () => number;
};
const LABELS: Record<string, string> = {
  serial: "Serial",
  value: "Value as shown",
  unit: "Unit as shown",
};
const KINDS: Record<Kind, string> = {
  label: "Label of a dialyzer",
  meter: "Display of a meter",
};

/** A photo gives a proposal. A person compares it and confirms each value. */
export function mountPhotos(
  root: HTMLElement,
  operations: PhotoOperations,
): () => void {
  let found: PhotoList | null = null;
  let sessions: SessionView[] = [];
  let trouble: string | null = null;
  let latest = 0;
  let kind: Kind = "label";
  let reply: string | null = null;
  const sender = { number: "" };
  const typed: Record<string, Record<string, string>> = {};
  const chosen: Record<string, { session: string; meter: string }> = {};
  const work = createWork(root, {
    render,
    look,
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
    refusals: {
      unknown_file_type: "Use a photo (JPEG, PNG or WebP).",
      file_too_large: "This photo is too large. The most is 5 MB.",
      already_decided: "This photo was checked before.",
      confirm_each_field: "Confirm each value.",
      unknown_session: "This session is not known here.",
    },
  });
  const { el, mark, button, input, part } = work;
  work.add("take", "dc-work-card");
  work.add("list", "dc-work-card");
  work.add("phone", "dc-work-card");
  const at = (): string =>
    new Date((operations.now ?? Date.now)()).toISOString();

  async function look(): Promise<void> {
    const mine = ++latest;
    try {
      const [answer, running] = await Promise.all([
        operations.read(),
        operations.running(),
      ]);
      if (work.closed() || mine !== latest) return;
      found = answer;
      sessions = running;
      trouble = null;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      trouble = refusal(error) ?? "No answer. This list may be out of date.";
    }
    render();
  }

  function chooser(
    name: string,
    text: string,
    disabled: boolean,
    send: (file: Blob) => void,
  ): HTMLElement {
    const label = el("label", "dc-work-field", text);
    const file = el("input");
    file.type = "file";
    file.accept = "image/jpeg,image/png,image/webp";
    file.disabled = disabled;
    mark(file, `field-${name}`);
    file.addEventListener("change", () => {
      if (file.files?.[0]) send(file.files[0]);
    });
    label.appendChild(file);
    return label;
  }

  function values(photo: PhotoReading): Record<string, string> {
    return (typed[photo.photo_id] ??= Object.fromEntries(
      photo.fields.map((field) => [field.name, field.value ?? ""]),
    ));
  }

  function review(photo: PhotoReading, right: boolean): void {
    const given = values(photo);
    const pick = chosen[photo.photo_id];
    const session = sessions.find((s) => s.session_id === pick?.session);
    if (right && photo.kind === "label" && !session)
      return work.invalid("list", "Choose the session of this dialyzer.");
    if (right && photo.kind === "meter" && !pick?.meter)
      return work.invalid("list", "Enter the meter from its label.");
    if (right && photo.fields.some(({ name }) => !given[name]?.trim()))
      return work.invalid("list", "Fill in each value, or say it is wrong.");
    const body: PhotoReviewRequest = right
      ? {
          reviewed_at: at(),
          decision: "confirmed",
          fields: Object.fromEntries(
            photo.fields.map(({ name }) => [name, given[name]!.trim()]),
          ),
          session_id: session?.session_id ?? null,
        }
      : { reviewed_at: at(), decision: "rejected" };
    let reviewed = false;
    const captured_at = at();
    const recordKey = (
      operations.createIdempotencyKey ?? (() => crypto.randomUUID())
    )();
    void work
      .submit("list", async (key) => {
        if (!reviewed)
          await operations.review({ key, photo_id: photo.photo_id, body });
        reviewed = true;
        if (!right) return "Kept as wrong. Enter it by hand.";
        if (photo.kind === "label") return "Confirmed. Now record its use.";
        await operations.record({
          key: recordKey,
          body: {
            meter_id: pick!.meter,
            value: given.value!.trim(),
            unit: given.unit!.trim(),
            captured_at,
          },
        });
        return "The reading is saved.";
      })
      .then(() => {
        if (right && reviewed && session && !work.closed())
          operations.openScan(session, given.serial!.trim());
      });
  }

  function render(): void {
    if (work.closed()) return;
    const off = found?.route === "off";
    const reading = work.busy("take");
    part("take", [found?.route, trouble, reading, kind], (card) => {
      card.appendChild(el("h2", undefined, "Read a photo"));
      if (trouble) {
        const node = el("p", "dc-work-note dc-work-bad", trouble);
        node.setAttribute("role", "alert");
        card.appendChild(node);
      }
      if (!found) return;
      if (off) {
        card.appendChild(
          el(
            "p",
            undefined,
            "Reading photos is switched off. Enter serials and readings by hand.",
          ),
        );
        return;
      }
      card.appendChild(
        el(
          "p",
          "dc-work-note",
          "Test stand-in. It only reads made-up pictures. Never take a photo with a name or a face.",
        ),
      );
      work.result(card, "take");
      for (const name of ["label", "meter"] as const) {
        const node = button(
          KINDS[name],
          "kind",
          name,
          () => {
            kind = name;
            render();
          },
          reading,
        );
        node.setAttribute("aria-pressed", String(kind === name));
        card.appendChild(node);
      }
      card.appendChild(
        chooser("photo", `Photo: ${KINDS[kind]}`, reading, (body) => {
          const input = { kind, occurred_at: at(), body };
          void work.submit("take", async (key) => {
            const { photo } = await operations.propose({ key, ...input });
            return photo.outcome === "proposed"
              ? "Read. Now compare it below."
              : photo.outcome === "unreadable"
                ? "This photo cannot be read. Enter it by hand."
                : "Photos cannot be read now. Enter it by hand.";
          });
        }),
      );
    });

    const busy = work.busy("list");
    part("list", [found?.photos, sessions, busy], (card) => {
      card.appendChild(el("h2", undefined, "Compare and confirm"));
      card.appendChild(
        button("Look again", "look", "true", () => void look(), busy),
      );
      work.result(card, "list");
      const open = (found?.photos ?? []).filter(
        (photo) => photo.outcome === "proposed" && !photo.review,
      );
      if (found && !open.length)
        card.appendChild(el("p", undefined, "No photo waits for you."));
      for (const photo of open) {
        const row = el("div", "dc-work-item");
        mark(row, "proposal", `${photo.kind}/${photo.origin}`);
        row.appendChild(
          el(
            "strong",
            undefined,
            `${KINDS[photo.kind as Kind]}${photo.origin === "bot" ? ", from your phone" : ""}`,
          ),
        );
        const by = el("small", undefined, `Read by ${photo.model}.`);
        mark(by, "read-by");
        row.appendChild(by);
        const given = values(photo);
        for (const field of photo.fields)
          row.appendChild(
            input(
              `${LABELS[field.name] ?? field.name}${field.confidence !== null && field.confidence < 0.8 ? " (hard to read, look closely)" : ""}`,
              `value-${field.name}`,
              given[field.name] ?? "",
              (value) => (given[field.name] = value),
              { disabled: busy },
            ),
          );
        const pick = (chosen[photo.photo_id] ??= { session: "", meter: "" });
        if (photo.kind === "label") {
          const label = el("label", "dc-work-field", "Session");
          const select = el("select");
          mark(select, "field-session");
          select.disabled = busy;
          for (const [value, text] of [
            ["", "Choose"],
            ...sessions.map((s) => [
              s.session_id,
              `${s.source_booking_id}, ${s.patient_ref}`,
            ]),
          ] as [string, string][]) {
            const option = el("option", undefined, text);
            option.value = value;
            option.selected = value === pick.session;
            select.appendChild(option);
          }
          select.addEventListener("change", () => {
            pick.session = select.value;
          });
          label.appendChild(select);
          row.appendChild(label);
        } else
          row.appendChild(
            input(
              "Meter (from its label)",
              "photo-meter",
              pick.meter,
              (value) => (pick.meter = value.trim()),
              { disabled: busy },
            ),
          );
        row.appendChild(
          button(
            "This is what I see",
            "right",
            photo.kind,
            () => review(photo, true),
            busy,
          ),
        );
        row.appendChild(
          button(
            "This is wrong",
            "wrong",
            photo.kind,
            () => review(photo, false),
            busy,
          ),
        );
        card.appendChild(row);
      }
    });

    const sending = work.busy("phone");
    part("phone", [found?.route, reply, sending], (card) => {
      if (found?.route !== "stand_in") return;
      card.appendChild(el("h2", undefined, "Test phone"));
      card.appendChild(
        el(
          "p",
          "dc-work-note",
          "This plays a phone that writes to the bot. No message leaves this system.",
        ),
      );
      work.result(card, "phone");
      card.appendChild(
        input(
          "Number of the phone",
          "sender",
          sender.number,
          (value) => (sender.number = value.replace(/\s/g, "")),
          { disabled: sending },
        ),
      );
      card.appendChild(
        chooser("bot-photo", "Send a photo of a label", sending, (body) => {
          if (!/^\+[1-9][0-9]{7,14}$/.test(sender.number))
            return work.invalid(
              "phone",
              "Write the number like +919800000001.",
            );
          const sent = { sent_at: at(), sender: sender.number, body };
          void work.submit("phone", async (key) => {
            const answer = await operations.message({
              message_id: `test:${key}`,
              ...sent,
            });
            reply = `${answer.outcome}`;
            return `The bot answers: ${answer.text}`;
          });
        }),
      );
      if (reply) mark(card, "reply", reply);
    });
  }
  render();
  void look();
  return work.close;
}
