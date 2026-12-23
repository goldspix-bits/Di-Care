import { mountScan } from "./scan.ts";
import type { ScanOperations, ScanReceipt } from "./types.ts";

export function createScanFixtureOperations(
  overrides: Partial<ScanOperations> = {},
): ScanOperations {
  let seq = 0;
  const receipts = new Map<string, ScanReceipt>();

  return {
    initialSessionRef: "SYN-SES-1",
    createRequestId: () => {
      seq += 1;
      return `syn-req-${seq}`;
    },
    submit: async ({ requestId, payload }) => {
      if (payload.dialyzerSerial === "REJECT-SERIAL") {
        const rejected: ScanReceipt = {
          requestId,
          status: "rejected",
          reason: "barcode_noncompliant",
        };
        receipts.set(requestId, rejected);
        return rejected;
      }
      const saved: ScanReceipt = {
        requestId,
        status: "saved",
        receivedAt: "2026-12-19T08:00:00Z",
      };
      receipts.set(requestId, saved);
      return saved;
    },
    lookupReceipt: async ({ requestId }) => {
      return (
        receipts.get(requestId) ?? {
          requestId,
          status: "pending",
          reason: "Not yet finalized",
        }
      );
    },
    ...overrides,
  };
}

export function mountScanFixture(root: HTMLElement): () => void {
  return mountScan(root, createScanFixtureOperations());
}
