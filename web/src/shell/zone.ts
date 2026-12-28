/**
 * The zone in which this tablet reads a time that somebody types, such as
 * "Asia/Kolkata, UTC+05:30". A tablet can be set to another one than its centre.
 */
export function tabletZone(at = new Date()): string {
  const ahead = -at.getTimezoneOffset();
  const two = (part: number) => String(Math.floor(part)).padStart(2, "0");
  const size = Math.abs(ahead);
  const { timeZone } = Intl.DateTimeFormat().resolvedOptions();
  return `${timeZone}, UTC${ahead < 0 ? "-" : "+"}${two(size / 60)}:${two(size % 60)}`;
}

/** The zone as it counts for a typed time, which can differ from the one of today. */
export function typedZone(typed: string): string {
  const zones = momentsOf(typed).map((one) => tabletZone(one));
  return zones.length ? [...new Set(zones)].join(" or ") : tabletZone();
}

/**
 * The moments that a typed local time can mean. When the clocks go back, an hour comes
 * twice, and when they go forward, one never comes.
 */
export function momentsOf(typed: string): Date[] {
  const guess = new Date(typed).getTime();
  const local = (at: number): number => {
    const there = new Date(at);
    return at - there.getTimezoneOffset() * 60_000;
  };
  // The same digits, read as if they were in UTC.
  const digits = Date.parse(`${typed}Z`);
  const steps = [-120, -60, -30, 0, 30, 60, 120];
  return steps
    .map((minutes) => guess + minutes * 60_000)
    .filter((at) => local(at) === digits)
    .map((at) => new Date(at));
}
