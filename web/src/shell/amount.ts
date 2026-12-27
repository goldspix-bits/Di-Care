// Currencies whose smallest unit is a hundredth. The documents use the same list.
const HUNDREDTHS = new Set(["EUR", "GBP", "INR", "USD"]);

export const hasHundredths = (currency: string): boolean =>
  HUNDREDTHS.has(currency);

/** Null if the number may already have been rounded when it was read. */
function exact(minor: string | number): string | null {
  return typeof minor === "number" && !Number.isSafeInteger(minor)
    ? null
    : String(minor);
}

/** "150000" becomes "1500.00". The amount stays text, so nothing is rounded. */
function split(minor: string, currency: string): string | null {
  const parts = /^(-?)(\d+)(?:\.0*)?$/.exec(minor);
  if (!parts || !hasHundredths(currency)) return null;
  const digits = parts[2]!.padStart(3, "0");
  return `${parts[1]}${digits.slice(0, -2)}.${digits.slice(-2)}`;
}

/**
 * "1500.00 INR". Another currency may have no decimals, or three, so its smallest
 * unit is named. An amount that cannot be shown exactly is never shown as another.
 */
export function amountText(minor: string | number, currency: string): string {
  const known = exact(minor);
  if (known === null) return `${currency} amount too large to show exactly`;
  const units = split(known, currency);
  return units
    ? `${units} ${currency}`
    : `${known} ${currency} in its smallest unit`;
}

/** The same with the currency first, as in the weekly document. */
export function documentAmount(
  minor: string | number,
  currency: string,
): string {
  const known = exact(minor);
  if (known === null) return amountText(minor, currency);
  const units = split(known, currency);
  return `${currency} ${units ?? `${known} in its smallest unit`}`;
}
