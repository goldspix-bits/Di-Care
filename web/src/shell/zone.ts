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
