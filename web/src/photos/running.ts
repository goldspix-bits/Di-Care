import type { RosterPage } from "../generated/client.ts";

type Page = Pick<RosterPage, "sessions" | "next_cursor">;
type Read = (input: {
  service_date: string;
  cursor: string | null;
}) => Promise<Page>;

const two = (n: number) => String(n).padStart(2, "0");
const day = (at: Date) =>
  `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())}`;

/** The treatments that run now. One that began yesterday can still run after midnight. */
export async function runningSessions(
  read: Read,
  now = new Date(),
): Promise<RosterPage["sessions"]> {
  const before = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
  const found: RosterPage["sessions"] = [];
  for (const service_date of [day(now), day(before)]) {
    let cursor: string | null = null;
    do {
      const page: Page = await read({ service_date, cursor });
      found.push(...page.sessions.filter(({ state }) => state === "started"));
      cursor = page.next_cursor;
    } while (cursor);
  }
  return found;
}
