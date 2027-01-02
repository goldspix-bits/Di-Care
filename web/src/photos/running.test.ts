import assert from "node:assert/strict";
import test from "node:test";
import { runningSessions } from "./running.ts";

const session = (session_id: string, state = "started") =>
  ({ session_id, state }) as never;

test("a treatment that runs past midnight is offered for a photo", async () => {
  const asked: unknown[] = [];
  const pages: Record<
    string,
    { sessions: never[]; next_cursor: string | null }
  > = {
    "2026-12-31": {
      sessions: [session("late"), session("done", "ended")],
      next_cursor: null,
    },
    "2027-01-01": { sessions: [session("one")], next_cursor: "more" },
    "2027-01-01/more": { sessions: [session("two")], next_cursor: null },
  };
  const found = await runningSessions(
    async ({ service_date, cursor }) => {
      asked.push([service_date, cursor]);
      return pages[cursor ? `${service_date}/${cursor}` : service_date]!;
    },
    new Date(2027, 0, 1, 0, 5),
  );
  assert.deepEqual(
    found.map((one) => one.session_id),
    ["one", "two", "late"],
  );
  assert.equal(asked.length, 3);
});
