import { parseScanReceipt } from "./contract.js";
import { mountScan } from "./scan.js";

type ShellOperation = (...args: never[]) => Promise<unknown>;

export type ShellScanOperations = {
  submit: ShellOperation;
  receipt: ShellOperation;
};

export function mountScanFromShell(
  root: HTMLElement,
  operations: ShellScanOperations,
): () => void {
  return mountScan(root, {
    submit: async () => {
      const raw = await operations.submit();
      return parseScanReceipt(raw);
    },
    lookupReceipt: async () => {
      const raw = await operations.receipt();
      return parseScanReceipt(raw);
    },
  });
}
