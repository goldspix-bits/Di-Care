import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { QuestionOperations } from "./questions.ts";

const { mountQuestions } = await import("./questions.ts");
const base = {
  topic: "scan_coverage",
  lines: [],
  weeks: [],
  week_start: null,
  as_of: null,
  screen: null,
  model: "stand-in",
};

test("a vague question asks for the week, and then shows its lines", async () => {
  const { page, root } = createPage();
  const sent: unknown[] = [];
  const opened: string[] = [];
  mountQuestions(root, {
    me: "me",
    open: (screen: string) => {
      opened.push(screen);
      return false;
    },
    ask: async (body: { week_start: string | null }) => {
      sent.push(body);
      return body.week_start
        ? {
            ...base,
            outcome: "answered",
            text: "Fell at 1 of 5 sites.",
            week_start: body.week_start,
            lines: [{ text: "SITE-1: down 50.0 points" }],
            screen: "Weekly report",
          }
        : {
            ...base,
            outcome: "clarify",
            text: "For which week?",
            weeks: ["2026-12-14", "2026-12-07"],
          };
    },
  } as unknown as QuestionOperations);
  const at = (selector: string) => page.querySelector(selector) as FakeElement;
  const click = async (selector: string) => {
    at(selector).click();
    await settle();
  };
  await click("[data-ask]");
  assert.equal(sent.length, 0);
  await click('[data-question="2"]');
  assert.ok(at('[data-answer="clarify/scan_coverage"]'));
  await click('[data-week="2026-12-14"]');
  assert.deepEqual(sent, [
    { text: "Where did scan coverage fall?", week_start: null },
    { text: "Where did scan coverage fall?", week_start: "2026-12-14" },
  ]);
  assert.match(page.textContent, /SITE-1: down 50\.0 points/);
  assert.match(page.textContent, /Only the places and lists that you may see/);
  await click("[data-open-screen]");
  assert.deepEqual(opened, ["Weekly report"]);
  assert.match(page.textContent, /not part of your work here/);
});
