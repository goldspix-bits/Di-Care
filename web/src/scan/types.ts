export type ScanTarget = "dialyzer" | "kit_lot" | "substitution" | "byo";

export type ComponentSubstitution = {
  planned: string;
  actual: string;
};

export type ManualUnverifiedEntry = {
  kind: "dialyzer" | "kit_lot" | "substitution";
  value: string;
  reason: string;
};

export type ByoVerification = {
  enabled: boolean;
  verifiedByStaff: boolean;
  labelRef: string;
};

export type ScanPayload = {
  sessionRef: string;
  dialyzerSerial: string;
  kitLots: string[];
  substitutions: ComponentSubstitution[];
  manualUnverifiedEntries: ManualUnverifiedEntry[];
  byoVerification: ByoVerification;
};

export type ReceiptStatus = "pending" | "saved" | "rejected";

export type ScanReceipt = {
  requestId: string;
  status: ReceiptStatus;
  receivedAt?: string;
  reason?: string;
  duplicateOfRequestId?: string;
};

export type ScanOperations = {
  submit: (input: {
    requestId: string;
    payload: ScanPayload;
  }) => Promise<ScanReceipt>;
  lookupReceipt: (input: { requestId: string }) => Promise<ScanReceipt>;
  createRequestId?: () => string;
  initialSessionRef?: string;
};
