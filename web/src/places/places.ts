import type {
  Look,
  OpenPlace,
  PlaceDecision,
  PlaceRequest,
  PlaceView,
  SettingsChange,
  SettingsRestore,
  SettingsRevision,
} from "../generated/client.ts";
import { createWork } from "../shell/work.js";
import { fromCode, refusal, toCode } from "../shell/words.js";
import { dress, readableUnderWhite } from "./look.js";

type Command<Body> = { key: string; body: Body };
export type PlacesOperations = {
  me: string;
  // Asks for the second factor. Call it directly from a click.
  confirm: (action: string, object_ref: string) => Promise<string>;
  readPlace: () => Promise<PlaceView>;
  change: (input: Command<SettingsChange>) => Promise<unknown>;
  restore: (input: Command<SettingsRestore>) => Promise<unknown>;
  requestPlace: (input: Command<PlaceRequest>) => Promise<unknown>;
  decidePlace: (
    input: Command<PlaceDecision> & { request_id: string },
  ) => Promise<unknown>;
  // Shows a saved look in the header of the page at once.
  wear?: (look: Look) => void;
  createIdempotencyKey?: () => string;
  now?: () => number;
};

const LARGEST = 100_000;
const CODE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$/;
const START: Look = {
  place_name: "",
  brand_name: "Di-Care",
  colour: "#103d39",
  logo: null,
};
const lookOf = ({ place_name, brand_name, colour, logo }: Look): Look => ({
  place_name,
  brand_name,
  colour,
  logo: logo ?? null,
});
const emptyPlace = () => ({
  name: "",
  newSite: true,
  code: "",
  region: "",
  timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
  entity: "new" as PlaceRequest["entity"],
  entityCode: "",
  reason: "",
});

/** For an administrator: how this place is named and shown, and new places. */
export function mountPlaces(
  root: HTMLElement,
  operations: PlacesOperations,
): () => void {
  let view: PlaceView | null = null;
  let trouble: string | null = null;
  let latest = 0;
  let draft: Look | null = null;
  // What the draft was made from. A newer revision must not be overwritten unseen.
  let base = 0;
  let picture = 0;
  let place = emptyPlace();
  let answer = "";
  let confirming = false;
  const work = createWork(root, {
    render,
    look,
    refusals: {
      already_decided: "Somebody else decided on this before.",
      code_in_use:
        "This site or entity code is in use already. Reject this request and ask again with another code.",
      not_independent: "You asked for this. Somebody else has to decide.",
      requester_left:
        "The person who asked is no longer an administrator here. Ask again yourself.",
      settings_changed:
        'Somebody else saved a change in the meantime. Choose "Leave it as it was" to see it, then change it again. Nothing was saved.',
      unknown_timezone:
        "This time zone is not known. Use a name such as Asia/Kolkata.",
    },
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
  });
  const { el, mark, button, part } = work;
  const put = (parent: HTMLElement, ...nodes: HTMLElement[]) =>
    nodes.forEach((node) => parent.appendChild(node));
  for (const name of ["look", "history", "requests", "place"])
    work.add(name, "dc-work-card");
  const at = () => new Date((operations.now ?? Date.now)()).toISOString();
  const present = (): SettingsRevision | undefined => view?.revisions[0];

  async function look(): Promise<void> {
    const mine = ++latest;
    try {
      const found = await operations.readPlace();
      if (work.closed() || mine !== latest) return;
      view = found;
      trouble = null;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      trouble = refusal(error) ?? "No answer. This page may be out of date.";
    }
    render();
  }

  function edit(): void {
    const now = present();
    draft = now ? lookOf(now) : { ...START };
    base = now?.revision ?? 0;
    work.forget("look");
    render();
  }

  async function readPicture(file: File | undefined): Promise<void> {
    if (!file || !draft) return;
    const mine = ++picture;
    const bytes = new Uint8Array(await file.arrayBuffer());
    if (work.closed() || mine !== picture || !draft) return;
    const png = [0x89, 0x50, 0x4e, 0x47].every((byte, n) => bytes[n] === byte);
    if (!png || bytes.length > LARGEST) {
      work.invalid("look", "Use a PNG picture of at most 100 kB.");
      return;
    }
    let text = "";
    bytes.forEach((byte) => (text += String.fromCharCode(byte)));
    draft.logo = btoa(text);
    render();
  }

  function saveLook(): void {
    if (!draft) return;
    const wanted: Look = {
      ...draft,
      place_name: draft.place_name.trim(),
      brand_name: draft.brand_name.trim(),
    };
    if (!wanted.place_name || !wanted.brand_name) {
      work.invalid("look", "Enter both names.");
      return;
    }
    if (!readableUnderWhite(wanted.colour)) {
      work.invalid(
        "look",
        "White text is hard to read on this colour. Choose a darker one.",
      );
      return;
    }
    const body = { changed_at: at(), base_revision: base, look: wanted };
    void work.submit("look", async (key) => {
      await operations.change({ key, body });
      draft = null;
      operations.wear?.(wanted);
      return "Saved. Everybody here sees it from their next sign-in.";
    });
  }

  function restore(earlier: SettingsRevision): void {
    const now = present();
    if (!now) return;
    const body = {
      changed_at: at(),
      base_revision: now.revision,
      revision: earlier.revision,
    };
    void work.submit("history", async (key) => {
      await operations.restore({ key, body });
      operations.wear?.(lookOf(earlier));
      return `Version ${earlier.revision} is used again.`;
    });
  }

  function ask(): void {
    const [name, code, region, timezone, entityCode] = [
      place.name,
      place.code,
      place.region,
      place.timezone,
      place.entityCode,
    ].map((value) => value.trim()) as [string, string, string, string, string];
    const reason = toCode(place.reason);
    const entity = place.newSite ? place.entity : "new";
    const codes = [
      ...(place.newSite ? [code, region] : []),
      ...(entity === "new" ? [entityCode] : []),
    ];
    const wrong =
      !name || !reason || (place.newSite && !timezone)
        ? "Enter the name, the codes and the reason."
        : !codes.every((value) => CODE.test(value))
          ? "Codes use letters, digits, - and _ only, without spaces."
          : null;
    if (wrong) {
      work.invalid("place", wrong);
      return;
    }
    const body: PlaceRequest = {
      requested_at: at(),
      place_name: name,
      site: place.newSite ? { code, region_code: region, timezone } : null,
      entity,
      entity_code: entity === "new" ? entityCode : null,
      reason,
    };
    void work.submit("place", async (key) => {
      await operations.requestPlace({ key, body });
      place = emptyPlace();
      return "Asked. The place is made when another administrator approves it.";
    });
  }

  async function decide(
    request: OpenPlace,
    verdict: PlaceDecision["verdict"],
  ): Promise<void> {
    const reason = toCode(answer);
    if (!reason) {
      work.invalid("requests", "Enter the reason for your decision.");
      return;
    }
    confirming = true;
    work.forget("requests");
    // The provider's window opens here, while the click still counts.
    const asked = operations.confirm(
      "access.decide",
      `place/${request.request_id}`,
    );
    render();
    let proof_id: string;
    try {
      proof_id = await asked;
    } catch {
      if (work.closed()) return;
      confirming = false;
      work.invalid(
        "requests",
        "The second factor was not confirmed. Nothing was sent.",
      );
      return;
    }
    if (work.closed()) return;
    confirming = false;
    const body = { decided_at: at(), verdict, reason, proof_id };
    void work.submit("requests", async (key) => {
      await operations.decidePlace({
        request_id: request.request_id,
        key,
        body,
      });
      answer = "";
      return verdict === "approve"
        ? `${request.place_name} is made. Choose it with "Change site" and add its staff there.`
        : `Rejected. ${request.place_name} is not made.`;
    });
  }

  function preview(card: HTMLElement, shown: Look): void {
    const header = el("div", "dc-work-banner");
    mark(header, "preview", shown.colour);
    dress(header, shown);
    card.appendChild(header);
  }

  function drawLook(): void {
    const busy = work.busy("look");
    const shows = [
      view !== null,
      present(),
      trouble,
      !draft,
      draft?.colour,
      draft?.logo,
      busy,
    ];
    part("look", shows, (card) => {
      card.appendChild(el("h2", undefined, "Name and look"));
      if (trouble) {
        const node = el("p", "dc-work-note dc-work-bad", trouble);
        node.setAttribute("role", "alert");
        mark(node, "trouble");
        card.appendChild(node);
      }
      card.appendChild(
        button("Look again", "look", "true", () => void look(), busy),
      );
      work.result(card, "look");
      if (!view) return;
      const held = draft;
      if (!held) {
        const now = present();
        if (now) {
          preview(card, now);
          card.appendChild(el("p", undefined, now.place_name));
        } else
          card.appendChild(el("p", undefined, "This place has no name yet."));
        card.appendChild(button("Change it", "edit", "true", edit, busy));
        return;
      }
      const disabled = { disabled: busy };
      const file = el(
        "label",
        "dc-work-field",
        "Logo, a PNG picture (optional)",
      );
      const chooser = el("input");
      chooser.type = "file";
      chooser.setAttribute("accept", "image/png");
      chooser.disabled = busy;
      mark(chooser, "field-logo");
      chooser.addEventListener(
        "change",
        () => void readPicture(chooser.files?.[0]),
      );
      file.appendChild(chooser);
      put(
        card,
        work.input(
          "Name of this place",
          "place-name",
          held.place_name,
          (value) => (held.place_name = value),
          disabled,
        ),
        work.input(
          "Name in the header",
          "brand-name",
          held.brand_name,
          (value) => (held.brand_name = value),
          { disabled: busy, changed: () => refresh(card, held) },
        ),
        work.input(
          "Colour of the header",
          "colour",
          held.colour,
          (value) => (held.colour = value.toLowerCase()),
          { type: "color", disabled: busy, changed: render },
        ),
        file,
      );
      if (held.logo)
        card.appendChild(
          button(
            "Use no logo",
            "no-logo",
            "true",
            () => {
              held.logo = null;
              render();
            },
            busy,
          ),
        );
      card.appendChild(el("p", undefined, "This is how it will look:"));
      preview(card, held);
      const actions = el("div", "dc-work-row");
      put(
        actions,
        button("Save this look", "save-look", "true", saveLook, busy),
        button(
          "Leave it as it was",
          "cancel",
          "true",
          () => {
            draft = null;
            render();
          },
          busy,
        ),
      );
      card.appendChild(actions);
    });
  }
  function refresh(card: HTMLElement, held: Look): void {
    const header = card.querySelector<HTMLElement>("[data-preview]");
    if (header) dress(header, held);
  }

  function drawHistory(): void {
    const busy = work.busy("history");
    part("history", [view?.revisions, busy], (card) => {
      card.appendChild(el("h2", undefined, "Earlier versions"));
      work.result(card, "history");
      const earlier = view?.revisions.slice(1) ?? [];
      if (!earlier.length)
        card.appendChild(el("p", undefined, "There are none."));
      for (const version of earlier) {
        const row = el("div", "dc-work-item");
        mark(row, "version", String(version.revision));
        put(
          row,
          el(
            "strong",
            undefined,
            `Version ${version.revision}: ${version.place_name}`,
          ),
          el(
            "p",
            undefined,
            `Saved ${new Date(version.changed_at).toLocaleString()} by ${version.changed_by === operations.me ? "you" : version.changed_by}.`,
          ),
        );
        preview(row, version);
        row.appendChild(
          button(
            "Use this one again",
            "restore",
            String(version.revision),
            () => restore(version),
            busy,
          ),
        );
        card.appendChild(row);
      }
    });
  }

  function drawRequests(): void {
    const busy = work.busy("requests") || confirming;
    part("requests", [view?.requests, confirming, busy], (card) => {
      card.appendChild(el("h2", undefined, "New places that wait"));
      work.result(card, "requests");
      if (confirming)
        card.appendChild(
          el(
            "p",
            "dc-work-note",
            "Confirm with your second factor in the other window.",
          ),
        );
      if (!view?.requests.length) {
        card.appendChild(el("p", undefined, "Nothing waits."));
        return;
      }
      card.appendChild(
        work.input(
          "Reason for your decision",
          "place-decision",
          answer,
          (value) => (answer = value),
          { disabled: busy, code: true },
        ),
      );
      for (const request of view.requests) {
        const row = el("div", "dc-work-item");
        mark(row, "place-request", request.place_name);
        const mine = request.requested_by === operations.me;
        put(
          row,
          el("strong", undefined, request.place_name),
          el(
            "p",
            undefined,
            `${request.site_code ? `New site ${request.site_code} in region ${request.region_code}, time zone ${request.timezone}` : "At this site"}. ${request.entity === "new" ? `New billing entity ${request.entity_code}` : request.entity === "same" ? "The billing entity of this place" : "Without a billing entity"}.`,
          ),
          el(
            "p",
            undefined,
            `Asked by ${mine ? "you" : request.requested_by}. Reason: ${fromCode(request.reason).toLowerCase()}.`,
          ),
        );
        if (mine)
          row.appendChild(
            el("p", undefined, "Another administrator has to decide."),
          );
        else {
          const actions = el("div", "dc-work-row");
          for (const [text, verdict] of [
            ["Approve", "approve"],
            ["Reject", "reject"],
          ] as const)
            actions.appendChild(
              button(
                text,
                `place-${verdict}`,
                request.place_name,
                () => void decide(request, verdict),
                busy,
              ),
            );
          row.appendChild(actions);
        }
        card.appendChild(row);
      }
    });
  }

  function drawPlace(): void {
    const busy = work.busy("place");
    part("place", [place.newSite, place.entity, busy], (card) => {
      const field = (
        text: string,
        name: string,
        which:
          | "name"
          | "code"
          | "region"
          | "timezone"
          | "entityCode"
          | "reason",
      ) =>
        card.appendChild(
          work.input(
            text,
            name,
            place[which],
            (value) => (place[which] = value),
            {
              disabled: busy,
              code: which === "reason",
            },
          ),
        );
      put(
        card,
        el("h2", undefined, "Ask for a new place"),
        el(
          "p",
          undefined,
          "You and the person who approves it become its first administrators, for 90 days.",
        ),
      );
      work.result(card, "place");
      field("Name of the new place", "new-name", "name");
      const pick = (
        text: string,
        name: string,
        value: string,
        choices: [string, string][],
        keep: (value: string) => void,
      ) =>
        card.appendChild(
          work.choice(
            text,
            name,
            value,
            choices,
            (chosen) => {
              keep(chosen);
              render();
            },
            busy,
          ),
        );
      pick(
        "Where",
        "where",
        place.newSite ? "new" : "here",
        [
          ["new", "A new site"],
          ["here", "This site, for another billing entity"],
        ],
        (value) => (place.newSite = value === "new"),
      );
      if (place.newSite) {
        field("Site code, as in the roster files", "site-code", "code");
        field("Region code", "region-code", "region");
        field("Time zone", "timezone", "timezone");
        pick(
          "Billing entity",
          "entity",
          place.entity,
          [
            ["new", "A new one"],
            ["same", "The one of this place"],
            ["none", "None"],
          ],
          (value) => (place.entity = value as PlaceRequest["entity"]),
        );
      }
      if (!place.newSite || place.entity === "new")
        field("Code of the new billing entity", "entity-code", "entityCode");
      field("Reason, for example second centre", "place-reason", "reason");
      card.appendChild(
        button("Ask for this place", "ask-place", "true", ask, busy),
      );
    });
  }

  function render(): void {
    if (work.closed()) return;
    drawLook();
    drawHistory();
    drawRequests();
    drawPlace();
  }

  render();
  void look();
  return work.close;
}
