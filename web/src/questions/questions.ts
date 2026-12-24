import type { Answer, Question } from "../generated/client.ts";
import { createWork } from "../shell/work.js";

export type QuestionOperations = {
  me: string;
  ask: (body: Question) => Promise<Answer>;
  // Opens another view of this place, if the person has it.
  open: (screen: string) => boolean;
};
export const QUESTIONS = [
  "Which site had the largest stock difference?",
  "Where did scan coverage fall?",
  "What is at risk next shift?",
  "Which services need review?",
];

/** Four approved questions. Every figure comes from the usual lists. */
export function mountQuestions(
  root: HTMLElement,
  operations: QuestionOperations,
): () => void {
  let answer: Answer | null = null;
  let asked = "";
  let typed = "";
  let missing = false;
  const work = createWork(root, {
    render,
    look: async () => {},
    me: operations.me,
    refusals: { invalid_request: "Write at least three letters." },
  });
  const { el, mark, button, input, part } = work;
  work.add("ask", "dc-work-card");
  work.add("answer", "dc-work-card");

  function ask(text: string, week_start?: string): void {
    if (text.trim().length < 3)
      return work.invalid("ask", "Write or choose a question.");
    asked = text.trim();
    answer = null;
    missing = false;
    const body = { text: asked, week_start: week_start ?? null };
    void work.submit("ask", async () => {
      answer = await operations.ask(body);
      return answer.outcome === "answered"
        ? "Answered below."
        : answer.outcome === "clarify"
          ? "One more thing is needed."
          : "This cannot be answered.";
    });
  }

  function render(): void {
    if (work.closed()) return;
    const busy = work.busy("ask");
    part("ask", busy, (card) => {
      card.appendChild(el("h2", undefined, "Ask a question"));
      work.result(card, "ask");
      QUESTIONS.forEach((text, n) =>
        card.appendChild(
          button(text, "question", String(n + 1), () => ask(text), busy),
        ),
      );
      card.appendChild(
        input(
          "Or in your own words",
          "question",
          typed,
          (value) => (typed = value),
          { disabled: busy },
        ),
      );
      card.appendChild(button("Ask", "ask", "true", () => ask(typed), busy));
    });
    part("answer", [answer, busy, missing], (card) => {
      if (!answer) return;
      const shown = answer;
      card.appendChild(el("h2", undefined, asked));
      const text = el("p", undefined, shown.text);
      mark(text, "answer", `${shown.outcome}/${shown.topic ?? "none"}`);
      card.appendChild(text);
      for (const week of shown.weeks ?? [])
        card.appendChild(
          button(`Week of ${week}`, "week", week, () => ask(asked, week), busy),
        );
      for (const line of shown.lines ?? [])
        card.appendChild(el("p", "dc-work-item", line.text));
      if (shown.outcome !== "answered") return;
      card.appendChild(
        el(
          "small",
          undefined,
          [
            shown.week_start ? `Week of ${shown.week_start}.` : "",
            shown.as_of
              ? `As of ${new Date(shown.as_of).toLocaleString()}.`
              : "",
            "Only the places and lists that you may see are counted.",
          ]
            .filter(Boolean)
            .join(" "),
        ),
      );
      if (shown.screen) {
        const screen = shown.screen;
        card.appendChild(
          button(`Open ${screen}`, "open-screen", screen, () => {
            missing = !operations.open(screen);
            render();
          }),
        );
        if (missing)
          card.appendChild(
            el("p", undefined, "This list is not part of your work here."),
          );
      }
    });
  }
  render();
  return work.close;
}
