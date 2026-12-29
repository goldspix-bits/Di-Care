import { documentAmount, hasHundredths } from "../shell/amount.js";

/** "3000.50" as 300050. Null when it is no amount with at most two decimals. */
export function minor(text: string): number | null {
  const found = /^(\d{1,12})(?:\.(\d{1,2}))?$/.exec(
    text.replace(/[,\s₹]/g, ""),
  );
  return found
    ? Number(found[1]) * 100 + Number((found[2] ?? "").padEnd(2, "0"))
    : null;
}

/** Digits only, never a float that rounds. Not every currency has hundredths. */
export function money(amount: number, currency = "INR"): string {
  if (!hasHundredths(currency)) return documentAmount(amount, currency);
  const digits = String(Math.abs(amount)).padStart(3, "0");
  const whole = Number(digits.slice(0, -2)).toLocaleString("en-IN");
  return `${amount < 0 ? "−" : ""}${currency === "INR" ? "₹" : `${currency} `}${whole}.${digits.slice(-2)}`;
}
