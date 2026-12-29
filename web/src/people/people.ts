import type {
  AccessDecision,
  AccessEnd,
  AccessRequest,
  HeadOfficeRequest,
  Grant,
  OpenRequest,
  People,
} from "../generated/client.ts";
import { createWork } from "../shell/work.js";
import { fromCode, refusal, toCode } from "../shell/words.js";

export type PeopleOperations = {
  me: string;
  // Asks for the second factor. Call it directly from a click.
  confirm: (action: string, object_ref: string) => Promise<string>;
  readPeople: () => Promise<People>;
  requestAccess: (input: {
    key: string;
    body: AccessRequest;
  }) => Promise<unknown>;
  requestHeadOffice: (input: {
    key: string;
    body: HeadOfficeRequest;
  }) => Promise<unknown>;
  decideAccess: (input: {
    request_id: string;
    key: string;
    body: AccessDecision;
  }) => Promise<unknown>;
  endAccess: (input: {
    grant_id: string;
    key: string;
    body: AccessEnd;
  }) => Promise<unknown>;
  createIdempotencyKey?: () => string;
  now?: () => number;
};

type Role = AccessRequest["role"] | "headoffice";
export const ROLES: [Role, string][] = [
  ["capture", "Nurse: gives care and ends clinical follow-up"],
  ["technician", "Technician: sessions, scans, water and machines"],
  ["stores", "Stores: counts, moves and corrects stock"],
  ["manager", "Manager: reports, tablets and follow-up"],
  ["medical", "Medical director: approves the reuse of dialyzers"],
  ["release", "Loop release: decides on the water loop"],
  ["warehouse", "Warehouse: receives and labels goods"],
  ["checker", "Stock checker: decides on stock corrections"],
  ["billing", "Billing: invoices and expenses"],
  ["approver", "Expense approver: decides on expenses"],
  ["auditor", "Auditor: looks up who read or did what"],
  ["headoffice", "Head office: compares all centres, without patients"],
  ["admin", "Administrator: gives and ends access"],
];
const STATES: Record<Grant["state"], string> = {
  active: "Works now",
  planned: "Starts later",
  waiting: "Approved. Waits for the relationship service",
  expired: "Over",
  ended: "Ended",
};
const roleName = (role: string) =>
  ROLES.find(([code]) => code === role)?.[1].split(":")[0] ?? fromCode(role);
const day = (value: string) => new Date(value).toLocaleDateString();
const DECIDE = "access.decide";
const emptyDraft = () => ({
  account: "",
  name: "",
  role: "",
  from: "",
  until: "",
  // For a renewal: the moment at which the present access ends.
  after: null as string | null,
  reason: "",
});

/** For an administrator: who may work here, in which role and until when. */
export function mountPeople(
  root: HTMLElement,
  operations: PeopleOperations,
): () => void {
  let people: People | null = null;
  let trouble: string | null = null;
  let latest = 0;
  let draft = emptyDraft();
  // Counts how often a button filled or emptied the form.
  let filled = 0;
  let answer = "";
  let confirming = false;
  // The access that is about to be ended, and why.
  let chosen: string | null = null;
  let leaving = "";
  let showOver = false;
  const work = createWork(root, {
    render,
    look,
    refusals: {
      already_decided: "Somebody else decided on this before.",
      already_ended: "This access ended before.",
      has_role_here:
        "This person has another role here in that time. End that one first, or let this one start later. Nothing was saved.",
      invalid_period:
        "Choose an end after today, a start within three months and at most one year.",
      not_independent:
        "You asked for this, or it is your own access. Somebody else has to decide.",
      own_access: "Another administrator has to end your access.",
      period_over: "The requested time is over. Ask again.",
    },
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
  });
  const { el, mark, button, part } = work;
  const put = (parent: HTMLElement, ...nodes: HTMLElement[]) =>
    nodes.forEach((node) => parent.appendChild(node));
  for (const name of ["requests", "grants", "ask"])
    work.add(name, "dc-work-card");
  const at = () => new Date((operations.now ?? Date.now)()).toISOString();

  async function look(): Promise<void> {
    const mine = ++latest;
    try {
      const found = await operations.readPeople();
      if (work.closed() || mine !== latest) return;
      people = found;
      trouble = null;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      trouble = refusal(error) ?? "No answer. This list may be out of date.";
    }
    render();
  }

  function who(person: string | null): string {
    if (person === null) return "the server's owner";
    if (person === operations.me) return "you";
    return (
      people?.grants.find((g) => g.person === person && g.person_name)
        ?.person_name ?? person
    );
  }

  function ask(): void {
    const account = draft.account.trim();
    const person_name = draft.name.trim();
    const reason = toCode(draft.reason);
    const role = ROLES.find(([code]) => code === draft.role)?.[0];
    if (!account || !person_name || !role || !draft.until || !reason) {
      work.invalid(
        "ask",
        "Enter the account, the name, the role, the last day and the reason.",
      );
      return;
    }
    const starts_at =
      draft.after ??
      (draft.from ? new Date(`${draft.from}T00:00:00`).toISOString() : at());
    const expires_at = new Date(`${draft.until}T23:59:59`).toISOString();
    if (expires_at <= starts_at) {
      work.invalid("ask", "The last day is before the start.");
      return;
    }
    const body: HeadOfficeRequest = {
      requested_at: at(),
      account,
      person_name,
      starts_at,
      expires_at,
      reason,
    };
    void work.submit("ask", async (key) => {
      if (role === "headoffice")
        await operations.requestHeadOffice({ key, body });
      else await operations.requestAccess({ key, body: { ...body, role } });
      draft = emptyDraft();
      return "Asked. It gives no access until another administrator approves it.";
    });
  }

  async function decide(
    request: OpenRequest,
    verdict: AccessDecision["verdict"],
  ): Promise<void> {
    const reason = toCode(answer);
    if (!reason) {
      work.invalid("requests", "Enter the reason for your decision.");
      return;
    }
    confirming = true;
    work.forget("requests");
    // The provider's window opens here, while the click still counts.
    const asked = operations.confirm(DECIDE, `access/${request.request_id}`);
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
    const body: AccessDecision = {
      decided_at: at(),
      verdict,
      reason,
      proof_id,
    };
    void work.submit("requests", async (key) => {
      await operations.decideAccess({
        request_id: request.request_id,
        key,
        body,
      });
      answer = "";
      return verdict === "approve"
        ? `Approved. ${request.person_name} can sign in and choose this place.`
        : `Rejected. ${request.person_name} gets no access from this.`;
    });
  }

  function end(grant: Grant): void {
    const reason = toCode(leaving);
    if (!reason) {
      work.invalid("grants", "Enter the reason.");
      return;
    }
    const body: AccessEnd = { ended_at: at(), reason };
    void work.submit("grants", async (key) => {
      await operations.endAccess({ grant_id: grant.grant_id, key, body });
      chosen = null;
      leaving = "";
      return `The access of ${grant.person_name ?? grant.account} has ended.`;
    });
  }

  function drawRequests(): void {
    const busy = work.busy("requests") || confirming;
    part("requests", [people, trouble, confirming, busy], (card) => {
      card.appendChild(el("h2", undefined, "Waiting for a decision"));
      if (trouble) {
        const node = el("p", "dc-work-note dc-work-bad", trouble);
        node.setAttribute("role", "alert");
        mark(node, "trouble");
        card.appendChild(node);
      }
      card.appendChild(
        button("Look again", "look", "true", () => void look(), busy),
      );
      work.result(card, "requests");
      if (confirming)
        card.appendChild(
          el(
            "p",
            "dc-work-note",
            "Confirm with your second factor in the other window.",
          ),
        );
      if (!people) return;
      if (!people.requests.length) {
        card.appendChild(el("p", undefined, "Nothing waits."));
        return;
      }
      card.appendChild(
        work.input(
          "Reason for your decision",
          "decision-reason",
          answer,
          (value) => (answer = value),
          { disabled: busy, code: true },
        ),
      );
      for (const request of people.requests) {
        const row = el("div", "dc-work-item");
        mark(row, "request", request.account);
        const mine = request.requested_by === operations.me;
        put(
          row,
          el("strong", undefined, request.person_name),
          el(
            "p",
            undefined,
            `${roleName(request.role)}, ${day(request.starts_at)} to ${day(request.expires_at)}. Account ${request.account}.`,
          ),
          el(
            "p",
            undefined,
            `Asked by ${who(request.requested_by)}. Reason: ${fromCode(request.reason).toLowerCase()}.`,
          ),
        );
        if (mine)
          row.appendChild(
            el("p", undefined, "Another administrator has to decide."),
          );
        else {
          const actions = el("div", "dc-work-row");
          put(
            actions,
            button(
              "Approve",
              "approve",
              request.account,
              () => void decide(request, "approve"),
              busy,
            ),
            button(
              "Reject",
              "reject",
              request.account,
              () => void decide(request, "reject"),
              busy,
            ),
          );
          row.appendChild(actions);
        }
        card.appendChild(row);
      }
    });
  }

  function drawGrant(grant: Grant, busy: boolean): HTMLElement {
    const row = el("div", "dc-work-item");
    mark(row, "grant", `${grant.account}/${grant.role}/${grant.state}`);
    const works = !["expired", "ended"].includes(grant.state);
    put(
      row,
      el("strong", undefined, grant.person_name ?? grant.account),
      el(
        "p",
        undefined,
        `${roleName(grant.role)}, ${day(grant.starts_at)} to ${day(grant.expires_at)}. ${STATES[grant.state]}${grant.ended_at ? ` ${day(grant.ended_at)} by ${who(grant.ended_by)}` : ""}.`,
      ),
      el(
        "p",
        undefined,
        `Account ${grant.account}. ${grant.approved_by ? `Asked by ${who(grant.requested_by)}, approved by ${who(grant.approved_by)}.` : "Set up together with this place."}${grant.covers_for ? ` Covers for ${who(grant.covers_for)}.` : ""}`,
      ),
    );
    if (!works) return row;
    if (chosen === grant.grant_id) {
      const actions = el("div", "dc-work-row");
      put(
        actions,
        button("End it now", "end", grant.account, () => end(grant), busy),
        button(
          "Keep it",
          "keep",
          grant.account,
          () => {
            chosen = null;
            render();
          },
          busy,
        ),
      );
      put(
        row,
        el(
          "p",
          "dc-work-bad-text",
          "This works at once. Entries that this person has not sent yet will not count.",
        ),
        work.input(
          "Reason, for example left the centre",
          "end-reason",
          leaving,
          (value) => (leaving = value),
          { disabled: busy, code: true },
        ),
        actions,
      );
      return row;
    }
    const actions = el("div", "dc-work-row");
    if (!grant.covers_for)
      actions.appendChild(
        button(
          "Renew",
          "renew",
          grant.account,
          () => {
            draft = {
              ...emptyDraft(),
              account: grant.account,
              name: grant.person_name ?? "",
              role: grant.role,
              after: grant.expires_at,
              reason: "renewal",
            };
            filled++;
            work.forget("ask");
            render();
          },
          busy || work.busy("ask"),
        ),
      );
    if (grant.person !== operations.me)
      actions.appendChild(
        button(
          "End access",
          "choose-end",
          grant.account,
          () => {
            chosen = grant.grant_id;
            leaving = "";
            work.forget("grants");
            render();
          },
          busy,
        ),
      );
    row.appendChild(actions);
    return row;
  }

  function drawGrants(): void {
    const busy = work.busy("grants");
    part(
      "grants",
      [people, chosen, showOver, busy, work.busy("ask")],
      (card) => {
        card.appendChild(el("h2", undefined, "Who may work here"));
        work.result(card, "grants");
        if (!people) return;
        const over = (g: Grant) => ["expired", "ended"].includes(g.state);
        for (const grant of people.grants.filter((g) => !over(g)))
          card.appendChild(drawGrant(grant, busy));
        const past = people.grants.filter(over);
        if (past.length)
          card.appendChild(
            button(
              showOver ? "Hide what is over" : `Show what is over`,
              "show-over",
              String(showOver),
              () => {
                showOver = !showOver;
                render();
              },
            ),
          );
        if (showOver)
          for (const grant of past) card.appendChild(drawGrant(grant, busy));
        if (people.more)
          card.appendChild(
            el("p", undefined, "There is older access that is not shown."),
          );
      },
    );
  }

  function drawAsk(): void {
    const busy = work.busy("ask");
    // Typing alone never redraws the form. A renewal fills it.
    part("ask", [busy, filled], (card) => {
      const disabled = { disabled: busy };
      put(
        card,
        el("h2", undefined, "Ask for access"),
        el(
          "p",
          undefined,
          "One role for each person at this place. Another administrator approves it.",
        ),
      );
      work.result(card, "ask");
      put(
        card,
        work.input(
          "Name",
          "name",
          draft.name,
          (value) => (draft.name = value),
          disabled,
        ),
        work.input(
          "Account ID from the sign-in service",
          "account",
          draft.account,
          (value) => (draft.account = value),
          disabled,
        ),
        work.choice(
          "Role",
          "role",
          draft.role,
          [["", "Choose"], ...ROLES],
          (value) => (draft.role = value),
          busy,
        ),
      );
      if (draft.after)
        put(
          card,
          el(
            "p",
            undefined,
            `Starts when the present access ends, on ${day(draft.after)}.`,
          ),
          button(
            "Start again with an empty form",
            "clear",
            "true",
            () => {
              draft = emptyDraft();
              filled++;
              render();
            },
            busy,
          ),
        );
      else
        card.appendChild(
          work.input(
            "First day (empty: now)",
            "from",
            draft.from,
            (value) => (draft.from = value),
            { type: "date", disabled: busy },
          ),
        );
      put(
        card,
        work.input(
          "Last day",
          "until",
          draft.until,
          (value) => (draft.until = value),
          { type: "date", disabled: busy },
        ),
        work.input(
          "Reason, for example new nurse",
          "reason",
          draft.reason,
          (value) => (draft.reason = value),
          { ...disabled, code: true },
        ),
        button("Ask for this access", "ask", "true", ask, busy),
      );
    });
  }

  function render(): void {
    if (work.closed()) return;
    drawRequests();
    drawGrants();
    drawAsk();
  }

  render();
  void look();
  return work.close;
}
