import { readMonthlyTotals, recordMonthlyTotals } from "../generated/client.js";
import { mountMonthly } from "./monthly.js";

export function mountMonthlyFromShell(
  root: HTMLElement,
  options: { csrf: () => string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const unmount = mountMonthly(root, {
    read: () => readMonthlyTotals({ signal }),
    record: (input) =>
      recordMonthlyTotals({ ...input, csrf: options.csrf(), signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
