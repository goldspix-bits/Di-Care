import type {
  DialyzerResult,
  DiscardRequest,
  Dispute,
  DisputeList,
  ReleaseTest,
  ReuseDecision,
  ReuseEnd,
  ReusePolicies,
  ReusePolicy,
  ReusePolicyRequest,
} from "../generated/client.ts";
import { createWork } from "../shell/work.js";
import { fromCode, refusal, toCode } from "../shell/words.js";

type Command<Body> = { key: string; body: Body };
export type ReuseOperations = {
  me: string;
  can: (action: string) => boolean;
  // Asks for the second factor. Call it directly from a click.
  confirm: (action: string, object_ref: string) => Promise<string>;
  readPolicies: () => Promise<ReusePolicies>;
  readDisputes: () => Promise<DisputeList>;
  request: (input: Command<ReusePolicyRequest>) => Promise<unknown>;
  decide: (
    input: Command<ReuseDecision> & { policy_id: string },
  ) => Promise<unknown>;
  end: (input: Command<ReuseEnd> & { policy_id: string }) => Promise<unknown>;
  test: (
    input: Command<ReleaseTest> & { serial: string },
  ) => Promise<DialyzerResult>;
  discard: (
    input: Command<DiscardRequest> & { serial: string },
  ) => Promise<DialyzerResult>;
  createIdempotencyKey?: () => string;
  now?: () => number;
};

const EVIDENCE = /^[A-Za-z0-9][A-Za-z0-9/_.:-]{0,199}$/;
const SERIAL = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;
// Null stands for the dialyzers that patients own.
const OWN = "own";
const STATES: Record<ReusePolicy["state"], string> = {
  open: "Waits for the medical director",
  in_force: "In force",
  rejected: "Rejected",
  ended: "Ended",
  replaced: "Replaced by a later one",
};
// Why a report could not be accepted next to the earlier ones.
const CONTESTED: Record<string, string> = {
  serial_changed: "somebody else used the dialyzer meanwhile",
  serial_in_use: "the dialyzer was in use elsewhere",
  serial_unavailable: "the dialyzer was held or discarded",
  uses_exhausted: "the dialyzer had no use left",
  release_missing: "the dialyzer had not passed its test",
  reuse_not_approved: "its reuse is not approved",
  wrong_patient: "the dialyzer belongs to another patient",
  use_already_recorded: "the session already had another dialyzer",
  session_not_delivered: "the session did not take place",
};
const CHECKS = [
  ["leak", "No leak"],
  ["clear", "No disinfectant left"],
  ["label", "The label can be read"],
] as const;
const emptyTest = () => ({
  serial: "",
  volume: "",
  leak: "",
  clear: "",
  label: "",
  evidence: "",
});
const emptyPolicy = () => ({
  item: "",
  uses: "",
  volume: "80",
  evidence: "",
  reason: "",
});
const whole = (text: string): number | null =>
  /^\d{1,3}$/.test(text.trim()) ? Number(text) : null;

/** Test and discard dialyzers, and decide which of them may be used again. */
export function mountReuse(
  root: HTMLElement,
  operations: ReuseOperations,
): () => void {
  let view: ReusePolicies | null = null;
  let trouble: string | null = null;
  let latest = 0;
  let test = emptyTest();
  let dropped = { serial: "", reason: "" };
  let picked = 0;
  let disputes: Dispute[] | null = null;
  let unread: string | null = null;
  let draft = emptyPolicy();
  let answer = "";
  let confirming = false;
  const { can } = operations;
  const work = createWork(root, {
    render,
    look,
    refusals: {
      already_decided: "Somebody else decided on this before.",
      already_discarded: "This dialyzer was discarded before.",
      no_test_due:
        "This dialyzer does not wait for a test. It is new, in use, on hold or tested already.",
      not_found: "This is not known here. Check what you entered.",
      not_independent: "You asked for this. Somebody else has to decide.",
      reuse_not_approved:
        "Reuse of this dialyzer is not approved. Discard it after its use.",
    },
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
  });
  const { el, mark, button, part } = work;
  if (can("reuse.test")) work.add("test", "dc-work-card");
  if (can("stock.discard")) work.add("discard", "dc-work-card");
  if (can("stock.read")) work.add("disputes", "dc-work-card");
  work.add("policies", "dc-work-card");
  if (can("reuse.request")) work.add("ask", "dc-work-card");
  const at = () => new Date((operations.now ?? Date.now)()).toISOString();

  async function lookDisputes(mine: number): Promise<void> {
    if (!can("stock.read")) return;
    try {
      const found = await operations.readDisputes();
      if (work.closed() || mine !== latest) return;
      disputes = found.disputes;
      unread = null;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      unread = refusal(error) ?? "No answer. This list may be out of date.";
    }
    render();
  }

  async function look(): Promise<void> {
    const mine = ++latest;
    void lookDisputes(mine);
    try {
      const found = await operations.readPolicies();
      if (work.closed() || mine !== latest) return;
      view = found;
      trouble = null;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      trouble = refusal(error) ?? "No answer. This list may be out of date.";
    }
    render();
  }

  function record(): void {
    const serial = test.serial.trim();
    const volume_pct = whole(test.volume);
    const evidence_ref = test.evidence.trim();
    if (
      !SERIAL.test(serial) ||
      volume_pct === null ||
      volume_pct > 100 ||
      !test.leak ||
      !test.clear ||
      !test.label ||
      !EVIDENCE.test(evidence_ref)
    ) {
      work.invalid(
        "test",
        "Scan the dialyzer, answer every check, enter the fibre volume from 0 to 100 and the number of the form without spaces.",
      );
      return;
    }
    const body: ReleaseTest = {
      tested_at: at(),
      volume_pct,
      leak_passed: test.leak === "yes",
      disinfectant_clear: test.clear === "yes",
      label_readable: test.label === "yes",
      evidence_ref,
    };
    void work.submit("test", async (key) => {
      const { serial: unit } = await operations.test({ serial, key, body });
      test = emptyTest();
      return unit.state === "AVAILABLE"
        ? `${unit.serial} passed. It is ready for use ${unit.uses + 1} of ${unit.max_uses}.`
        : `${unit.serial} failed and is discarded. Do not use it again.`;
    });
  }

  function discard(): void {
    const serial = dropped.serial.trim();
    const reason = toCode(dropped.reason);
    if (!SERIAL.test(serial) || !reason) {
      work.invalid("discard", "Scan the dialyzer and enter the reason.");
      return;
    }
    const body: DiscardRequest = { discarded_at: at(), reason };
    void work.submit("discard", async (key) => {
      const done = await operations.discard({ serial, key, body });
      dropped = { serial: "", reason: "" };
      return `${done.serial.serial} is discarded. Nobody can use it again.`;
    });
  }

  function ask(): void {
    const max_uses = whole(draft.uses);
    const min_volume_pct = whole(draft.volume);
    const evidence_ref = draft.evidence.trim();
    const reason = toCode(draft.reason);
    if (
      !draft.item ||
      max_uses === null ||
      max_uses < 2 ||
      max_uses > 50 ||
      min_volume_pct === null ||
      min_volume_pct < 80 ||
      min_volume_pct > 100 ||
      !EVIDENCE.test(evidence_ref) ||
      !reason
    ) {
      work.invalid(
        "ask",
        "Choose the dialyzer, 2 to 50 uses, a least volume of 80 to 100, the number of the permission without spaces, and the reason.",
      );
      return;
    }
    const body: ReusePolicyRequest = {
      requested_at: at(),
      item_id: draft.item === OWN ? null : draft.item,
      max_uses,
      min_volume_pct,
      evidence_ref,
      reason,
    };
    void work.submit("ask", async (key) => {
      await operations.request({ key, body });
      draft = emptyPolicy();
      return "Asked. Every dialyzer stays single use until the medical director approves this.";
    });
  }

  function reasonGiven(): string | null {
    const reason = toCode(answer);
    if (!reason)
      work.invalid("policies", "Enter the reason for your decision.");
    return reason || null;
  }

  async function decide(
    policy: ReusePolicy,
    verdict: ReuseDecision["verdict"],
  ): Promise<void> {
    const reason = reasonGiven();
    if (!reason) return;
    confirming = true;
    work.forget("policies");
    // The provider's window opens here, while the click still counts.
    const asked = operations.confirm(
      "reuse.decide",
      `reuse/${policy.policy_id}`,
    );
    render();
    let proof_id: string;
    try {
      proof_id = await asked;
    } catch {
      if (work.closed()) return;
      confirming = false;
      work.invalid(
        "policies",
        "The second factor was not confirmed. Nothing was sent.",
      );
      return;
    }
    if (work.closed()) return;
    confirming = false;
    const body: ReuseDecision = {
      decided_at: at(),
      verdict,
      reason,
      proof_id,
    };
    void work.submit("policies", async (key) => {
      await operations.decide({ policy_id: policy.policy_id, key, body });
      answer = "";
      return verdict === "approve"
        ? "Approved. It counts for dialyzers that get their label from now on."
        : "Rejected. These dialyzers stay single use.";
    });
  }

  function end(policy: ReusePolicy): void {
    const reason = reasonGiven();
    if (!reason) return;
    const body: ReuseEnd = { ended_at: at(), reason };
    void work.submit("policies", async (key) => {
      await operations.end({ policy_id: policy.policy_id, key, body });
      answer = "";
      return "Ended. No dialyzer of this kind may be used again.";
    });
  }

  const nameOf = (policy: ReusePolicy): string =>
    policy.item_id === null
      ? "Patients' own dialyzers"
      : (policy.item_code ?? policy.item_id);

  function drawTest(): void {
    const busy = work.busy("test");
    part("test", [test.leak, test.clear, test.label, busy], (card) => {
      card.appendChild(el("h2", undefined, "Test after the cleaning"));
      work.result(card, "test");
      const field = (
        text: string,
        name: "serial" | "volume" | "evidence",
      ): void => {
        card.appendChild(
          work.input(
            text,
            `test-${name}`,
            test[name],
            (v) => (test[name] = v),
            {
              disabled: busy,
            },
          ),
        );
      };
      field("Dialyzer (scan the label)", "serial");
      field("Fibre volume, in percent of the first one", "volume");
      for (const [name, text] of CHECKS)
        card.appendChild(
          work.choice(
            text,
            `test-${name}`,
            test[name],
            [
              ["", "Choose"],
              ["yes", "Yes"],
              ["no", "No"],
            ],
            (value) => (test[name] = value),
            busy,
          ),
        );
      field("Number of the test form", "evidence");
      card.appendChild(button("Save the test", "test", "true", record, busy));
    });
  }

  function drawDiscard(): void {
    const busy = work.busy("discard");
    part("discard", [busy, picked], (card) => {
      card.appendChild(el("h2", undefined, "Discard a dialyzer"));
      card.appendChild(
        el(
          "p",
          undefined,
          "You can discard a suspect dialyzer at any time. This cannot be undone.",
        ),
      );
      work.result(card, "discard");
      card.appendChild(
        work.input(
          "Dialyzer (scan the label)",
          "discard-serial",
          dropped.serial,
          (value) => (dropped.serial = value),
          { disabled: busy },
        ),
      );
      card.appendChild(
        work.input(
          "Reason, for example blood leak",
          "discard-reason",
          dropped.reason,
          (value) => (dropped.reason = value),
          { disabled: busy, code: true },
        ),
      );
      card.appendChild(button("Discard it", "discard", "true", discard, busy));
    });
  }

  function drawPolicy(policy: ReusePolicy, busy: boolean): HTMLElement {
    const row = el("div", "dc-work-item");
    mark(row, "policy", `${policy.item_code ?? OWN}/${policy.state}`);
    row.appendChild(el("strong", undefined, nameOf(policy)));
    row.appendChild(
      el(
        "p",
        undefined,
        `${policy.max_uses} uses, fibre volume at least ${policy.min_volume_pct} percent. ${STATES[policy.state]}.`,
      ),
    );
    row.appendChild(
      el(
        "p",
        undefined,
        `Permission ${policy.evidence_ref}. Reason: ${fromCode(policy.reason).toLowerCase()}.`,
      ),
    );
    if (!can("reuse.decide")) return row;
    const actions = el("div", "dc-work-row");
    const id = policy.policy_id;
    if (policy.state === "open" && policy.requested_by === operations.me)
      row.appendChild(el("p", undefined, "Somebody else has to decide."));
    else if (policy.state === "open") {
      actions.appendChild(
        button(
          "Approve",
          "approve",
          id,
          () => void decide(policy, "approve"),
          busy,
        ),
      );
      actions.appendChild(
        button(
          "Reject",
          "reject",
          id,
          () => void decide(policy, "reject"),
          busy,
        ),
      );
    } else if (policy.state === "in_force")
      actions.appendChild(
        button("End reuse now", "end", id, () => end(policy), busy),
      );
    row.appendChild(actions);
    return row;
  }

  function drawPolicies(): void {
    const busy = work.busy("policies") || confirming;
    const discarding = work.busy("discard");
    part("disputes", [disputes, unread, discarding], (card) => {
      card.appendChild(el("h2", undefined, "Reports that do not fit together"));
      if (unread) {
        const node = el("p", "dc-work-note dc-work-bad", unread);
        node.setAttribute("role", "alert");
        card.appendChild(node);
      }
      if (!disputes) return;
      if (!disputes.length) {
        card.appendChild(el("p", undefined, "None. Every report fits."));
        return;
      }
      for (const dispute of disputes) {
        const row = el("div", "dc-work-item");
        mark(row, "dispute", dispute.serial);
        row.appendChild(
          el(
            "strong",
            undefined,
            dispute.discarded
              ? `${dispute.serial} is discarded. Its reports stay on record.`
              : `${dispute.serial} is on hold. Nobody may use it.`,
          ),
        );
        for (const claim of dispute.claims) {
          const why = CONTESTED[claim.reason ?? ""] ?? claim.reason;
          row.appendChild(
            el(
              "p",
              undefined,
              `${claim.serial && claim.serial !== dispute.serial ? `Reported for ${claim.serial}. ` : ""}Used ${new Date(claim.occurred_at).toLocaleString()} for patient ${claim.patient_id.slice(0, 8)}, reported ${new Date(claim.received_at).toLocaleString()}. ${claim.decision === "accepted" ? "This was accepted first." : `Not accepted: ${why}.`}`,
            ),
          );
        }
        if (!dispute.discarded && can("stock.discard"))
          row.appendChild(
            button(
              "Discard this one",
              "pick",
              dispute.serial,
              () => {
                dropped = {
                  serial: dispute.serial,
                  reason: "Reports do not fit together",
                };
                picked++;
                work.forget("discard");
                render();
              },
              discarding,
            ),
          );
        card.appendChild(row);
      }
    });

    part("policies", [view, trouble, confirming, busy], (card) => {
      card.appendChild(
        el("h2", undefined, "Which dialyzers may be used again"),
      );
      if (trouble) {
        const node = el("p", "dc-work-note dc-work-bad", trouble);
        node.setAttribute("role", "alert");
        mark(node, "trouble");
        card.appendChild(node);
      }
      card.appendChild(
        button("Look again", "look", "true", () => void look(), busy),
      );
      work.result(card, "policies");
      if (confirming)
        card.appendChild(
          el(
            "p",
            "dc-work-note",
            "Confirm with your second factor in the other window.",
          ),
        );
      if (!view) return;
      if (!view.policies.some((policy) => policy.state === "in_force"))
        card.appendChild(
          el("p", undefined, "Every dialyzer is used once and then discarded."),
        );
      if (
        can("reuse.decide") &&
        view.policies.some((p) => ["open", "in_force"].includes(p.state))
      )
        card.appendChild(
          work.input(
            "Reason for your decision",
            "decision-reason",
            answer,
            (value) => (answer = value),
            { disabled: busy, code: true },
          ),
        );
      for (const policy of view.policies)
        card.appendChild(drawPolicy(policy, busy));
    });
  }

  function drawAsk(): void {
    const busy = work.busy("ask");
    part("ask", [view?.items, busy], (card) => {
      card.appendChild(el("h2", undefined, "Ask for reuse"));
      card.appendChild(
        el(
          "p",
          undefined,
          "The maker and the contract must permit it. The medical director decides.",
        ),
      );
      work.result(card, "ask");
      card.appendChild(
        work.choice(
          "Dialyzer",
          "policy-item",
          draft.item,
          [
            ["", "Choose"],
            ...(view?.items ?? []).map((item): [string, string] => [
              item.item_id,
              item.code,
            ]),
            [OWN, "Patients' own dialyzers"],
          ],
          (value) => (draft.item = value),
          busy,
        ),
      );
      const fields = [
        ["Most uses, with the first one", "uses"],
        ["Least fibre volume in percent", "volume"],
        ["Number of the maker's permission", "evidence"],
        ["Reason", "reason"],
      ] as const;
      for (const [text, name] of fields)
        card.appendChild(
          work.input(
            text,
            `policy-${name}`,
            draft[name],
            (value) => (draft[name] = value),
            { disabled: busy, code: name === "reason" },
          ),
        );
      card.appendChild(button("Ask", "ask", "true", ask, busy));
    });
  }

  function render(): void {
    if (work.closed()) return;
    drawTest();
    drawDiscard();
    drawPolicies();
    drawAsk();
  }

  render();
  void look();
  return work.close;
}
