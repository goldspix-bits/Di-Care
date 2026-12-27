// Currencies whose smallest unit is a hundredth. The documents use the same list.
const HUNDREDTHS = new Set(["EUR", "GBP", "INR", "USD"]);

export const hasHundredths = (currency: string): boolean =>
  HUNDREDTHS.has(currency);

/**
 * "150000" and INR become "1500.00". The amount stays text, so nothing is rounded.
 *
 * Another currency may have no decimals, or three, so its smallest unit is named.
 * A number that this browser cannot hold exactly is never shown as another one.
 */
export function inUnits(minor: string | number, currency: string): string {
  if (typeof minor === "number" && !Number.isSafeInteger(minor))
    return "too large to show exactly";
  const [, sign, whole, rest] =
    /^(-?)(\d+)(?:\.(\d+))?$/.exec(String(minor)) ?? [];
  if (
    whole === undefined ||
    !hasHundredths(currency) ||
    /[1-9]/.test(rest ?? "")
  )
    return `${minor} in its smallest unit`;
  const digits = whole.padStart(3, "0");
  return `${sign}${digits.slice(0, -2)}.${digits.slice(-2)}`;
}
