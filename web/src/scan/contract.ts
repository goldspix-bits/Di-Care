import type { ReceiptStatus, ScanReceipt } from "./types.ts";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isReceiptStatus(value: unknown): value is ReceiptStatus {
  return value === "pending" || value === "saved" || value === "rejected";
}

export function parseScanReceipt(value: unknown): ScanReceipt {
  if (!isRecord(value)) {
    throw new Error("Invalid scan receipt response");
  }
  if (typeof value.requestId !== "string" || !value.requestId.trim()) {
    throw new Error("Invalid scan receipt requestId");
  }
  if (!isReceiptStatus(value.status)) {
    throw new Error("Invalid scan receipt status");
  }
  if (value.receivedAt !== undefined && typeof value.receivedAt !== "string") {
    throw new Error("Invalid scan receipt receivedAt");
  }
  if (value.reason !== undefined && typeof value.reason !== "string") {
    throw new Error("Invalid scan receipt reason");
  }
  if (
    value.duplicateOfRequestId !== undefined &&
    typeof value.duplicateOfRequestId !== "string"
  ) {
    throw new Error("Invalid scan receipt duplicateOfRequestId");
  }
  return {
    requestId: value.requestId,
    status: value.status,
    receivedAt: value.receivedAt,
    reason: value.reason,
    duplicateOfRequestId: value.duplicateOfRequestId,
  };
}
