// Wording that every work screen shares.
const COMMON: Record<string, string> = {
  unknown_owner: "This owner does not work here.",
  due_in_past: "The due time has passed. Choose a later one.",
  time_in_future: "The time is in the future. Check the clock of this device.",
  command_conflict: "This request was already used for something else.",
  invalid_request: "Check what you entered.",
  not_found: "This no longer exists here. Look at the list again.",
};

/** Null means that no answer settled it. The same request has to be sent again. */
export function refusal(
  error: unknown,
  known: Record<string, string> = {},
): string | null {
  const { status, detail } = (error ?? {}) as {
    status?: unknown;
    detail?: { code?: string } | null;
  };
  if (typeof status !== "number" || status >= 500) return null;
  if (status === 401) return "Your session ended. Sign in again.";
  const code = detail?.code ?? "";
  const text = known[code] ?? COMMON[code];
  if (text) return text;
  if (status === 403) return "You may not do this here.";
  return `This was refused (${code || status}).`;
}

/** 60.500000 is shown as 60.5. No digit that counts is lost. */
export function plain(value: string): string {
  return value.includes(".") ? value.replace(/\.?0+$/, "") : value;
}

// The longest code that the server keeps.
const LONGEST = 64;

function codeOf(text: string): string {
  const words = text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
  return /^[0-9]/.test(words) ? `nr_${words}` : words;
}
/** By how many characters a text is too long to be saved. */
export const tooLong = (text: string): number =>
  Math.max(0, codeOf(text).length - LONGEST);

/**
 * Reasons are short codes, so "Pump leaks" becomes pump_leaks.
 * A longer text gives none, because its end could be what matters.
 */
export function toCode(text: string): string {
  return tooLong(text) ? "" : codeOf(text);
}
export function fromCode(code: string): string {
  const text = code.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}
