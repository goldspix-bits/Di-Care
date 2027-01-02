import { createWork } from "./work.js";

export type Person = { id: string; name: string };
export type UnlockOperations = {
  people: Person[];
  // Somebody chose a name, so a code can stand in the field from now on.
  begun?: () => void;
  unlock: (person: string, code: string) => Promise<void>;
};
const CODE = /^[0-9]{6}$/;
const messages = {
  login_required:
    "This code was not accepted. After five wrong codes, only a full sign-in helps.",
  forbidden: "You have no access here any more. Ask your administrator.",
};
const digits = (label: HTMLElement): HTMLElement => {
  const field = label.querySelector("input");
  field?.setAttribute("inputmode", "numeric");
  field?.setAttribute("maxlength", "6");
  field?.setAttribute("autocomplete", "off");
  return label;
};
// The shared wording reads a 401 as the end of a session, which is wrong here.
const explained = (error: unknown): unknown =>
  (error as { status?: number }).status === 401
    ? { status: 403, detail: { code: "login_required" } }
    : error;

/** The people who can open this locked tablet with their own short code. */
export function mountUnlock(
  root: HTMLElement,
  operations: UnlockOperations,
): () => void {
  let chosen: Person | null = null;
  let code = "";
  const work = createWork(root, {
    render,
    look: async () => {},
    refusals: messages,
    me: "",
  });
  const { el, button, part } = work;
  work.add("unlock", "dc-work-card");

  function open(person: Person): void {
    const entered = code;
    if (!CODE.test(entered)) {
      work.invalid("unlock", "Enter your six digits.");
      return;
    }
    code = "";
    void work.submit("unlock", async () => {
      try {
        await operations.unlock(person.id, entered);
      } catch (error) {
        throw explained(error);
      }
      return `Welcome back, ${person.name}.`;
    });
  }

  function render(): void {
    if (work.closed()) return;
    const busy = work.busy("unlock");
    part("unlock", [chosen, busy], (card) => {
      card.appendChild(el("h2", undefined, "Who is working?"));
      const list = el("div", "dc-work-row");
      for (const person of operations.people)
        list.appendChild(
          button(
            person.name,
            "person",
            person.name,
            () => {
              chosen = person;
              code = "";
              operations.begun?.();
              work.forget("unlock");
              render();
            },
            busy,
          ),
        );
      card.appendChild(list);
      work.result(card, "unlock");
      if (!chosen) return;
      const person = chosen;
      card.appendChild(
        digits(
          work.input(
            `Code of ${person.name}`,
            "code",
            code,
            (v) => (code = v),
            {
              type: "password",
              disabled: busy,
            },
          ),
        ),
      );
      card.appendChild(
        button("Unlock", "unlock", "true", () => open(person), busy),
      );
    });
  }

  render();
  return work.close;
}

export type CodeOperations = {
  // The name under which this person already has a code on this tablet.
  name: string | null;
  setCode: (name: string, code: string) => Promise<void>;
};

/** Lets the signed-in person choose a short code for this tablet. */
export function mountCode(
  root: HTMLElement,
  operations: CodeOperations,
): () => void {
  let held = operations.name;
  let open = false;
  let name = held ?? "";
  let code = "";
  let again = "";
  const work = createWork(root, {
    render,
    look: async () => {},
    refusals: {
      code_too_simple:
        "This code is easy to guess. Do not repeat one digit or count up or down.",
      not_a_tablet:
        "This tablet is not set up for your centre. Ask your manager.",
    },
    me: "",
  });
  const { el, button, part } = work;
  work.add("code", "dc-work-card");

  function save(): void {
    const shown = name.trim();
    const entered = code;
    if (
      !shown ||
      shown.length > 40 ||
      !CODE.test(entered) ||
      entered !== again
    ) {
      // The fields are drawn again without them.
      code = again = "";
      work.invalid(
        "code",
        "Enter a name of up to 40 letters and the same six digits twice.",
      );
      return;
    }
    code = again = "";
    void work.submit("code", async () => {
      await operations.setCode(shown, entered);
      held = shown;
      open = false;
      return `${shown} can now unlock this tablet with the code, for this shift.`;
    });
  }

  function render(): void {
    if (work.closed()) return;
    const busy = work.busy("code");
    part("code", [held, open, busy], (card) => {
      work.result(card, "code");
      if (!open) {
        card.appendChild(
          button(
            held
              ? "Change my code for this tablet"
              : "Set a code for this tablet",
            "choose-code",
            "true",
            () => {
              open = true;
              work.forget("code");
              render();
            },
          ),
        );
        return;
      }
      card.appendChild(
        el(
          "p",
          undefined,
          "The code opens your work again on this tablet only, for 12 hours after your sign-in. Do not share it.",
        ),
      );
      card.appendChild(
        work.input("Name shown here", "code-name", name, (v) => (name = v), {
          disabled: busy,
        }),
      );
      for (const [text, field, keep] of [
        ["Six digits", "code-new", (v: string) => (code = v)],
        ["The same digits again", "code-again", (v: string) => (again = v)],
      ] as const)
        card.appendChild(
          digits(
            work.input(text, field, "", keep, {
              type: "password",
              disabled: busy,
            }),
          ),
        );
      card.appendChild(
        button("Save the code", "save-code", "true", save, busy),
      );
    });
  }

  render();
  return work.close;
}
