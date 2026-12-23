export type BookingKey = {
  operator_id: string;
  site_id: string;
  entity_id: string | null;
  source: string;
  source_booking_id: string;
};

export type Booking = {
  line: number;
  key: BookingKey;
  service_date: string;
  shift_code: string;
  patient_ref: string;
  booked_service: string;
  payer_code: string;
};

export type RowError = {
  line: number;
  code: string;
  field?: string | null;
};

export type Preview = {
  source: string;
  checksum: string;
  expected: number;
  accepted: Booking[];
  duplicates: number[];
  rejected: RowError[];
};

export type LastImport = {
  id: string;
  source_date: string;
  received_at: string;
  checksum: string;
};

export type ScopedPreview = {
  preview: Preview;
  last_good_import: LastImport | null;
};

export type BookingReadiness =
  | "ready"
  | "unknown"
  | "stale"
  | "held"
  | "active"
  | "ended";

export type AbhaStatus = "verified" | "missing" | "unlinked";

export type SessionOutcome =
  | "completed"
  | "terminated_early"
  | "no_show"
  | "rescheduled";

export type BookingStatusRecord = {
  readiness: BookingReadiness;
  abhaStatus?: AbhaStatus;
  sessionId?: string;
  outcome?: SessionOutcome;
  note?: string;
};

export type CommitResult = {
  importBatch: LastImport;
  bookings: Booking[];
  statuses?: Record<string, BookingStatusRecord>;
};

export type StartResult = {
  sessionId: string;
  status: "active";
};

export type OutcomeResult = {
  sessionId?: string;
  outcome: SessionOutcome;
  status: "ended";
};

export type RosterOperations = {
  preview: (input: {
    fileName: string;
    content: string;
    checksum?: string;
  }) => Promise<ScopedPreview>;
  commit: (input: { preview: Preview }) => Promise<CommitResult>;
  start: (input: { booking: Booking; confirmed: true }) => Promise<StartResult>;
  outcome: (input: {
    booking: Booking;
    sessionId?: string;
    outcome: SessionOutcome;
  }) => Promise<OutcomeResult>;
  initialLastImport?: LastImport | null;
  initialStatuses?: Record<string, BookingStatusRecord>;
};
