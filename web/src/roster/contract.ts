import type {
  Booking,
  BookingKey,
  LastImport,
  Preview,
  RowError,
  ScopedPreview,
} from "./types.ts";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isString(value: unknown): value is string {
  return typeof value === "string";
}

function isNullableString(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

function isNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function isBookingKey(value: unknown): value is BookingKey {
  if (!isRecord(value)) return false;
  return (
    isString(value.operator_id) &&
    isString(value.site_id) &&
    isNullableString(value.entity_id) &&
    isString(value.source) &&
    isString(value.source_booking_id)
  );
}

function isBooking(value: unknown): value is Booking {
  if (!isRecord(value)) return false;
  return (
    isNumber(value.line) &&
    isBookingKey(value.key) &&
    isString(value.service_date) &&
    isString(value.shift_code) &&
    isString(value.patient_ref) &&
    isString(value.booked_service) &&
    isString(value.payer_code)
  );
}

function isRowError(value: unknown): value is RowError {
  if (!isRecord(value)) return false;
  if (!isNumber(value.line) || !isString(value.code)) return false;
  return (
    value.field === undefined ||
    value.field === null ||
    typeof value.field === "string"
  );
}

function isLastImport(value: unknown): value is LastImport {
  if (!isRecord(value)) return false;
  return (
    isString(value.id) &&
    isString(value.source_date) &&
    isString(value.received_at) &&
    isString(value.checksum)
  );
}

function isPreview(value: unknown): value is Preview {
  if (!isRecord(value)) return false;
  return (
    isString(value.source) &&
    isString(value.checksum) &&
    isNumber(value.expected) &&
    Array.isArray(value.accepted) &&
    value.accepted.every(isBooking) &&
    Array.isArray(value.duplicates) &&
    value.duplicates.every(isNumber) &&
    Array.isArray(value.rejected) &&
    value.rejected.every(isRowError)
  );
}

export function parseScopedPreview(value: unknown): ScopedPreview {
  if (!isRecord(value)) {
    throw new Error("Invalid roster preview response");
  }
  if (!isPreview(value.preview)) {
    throw new Error("Invalid roster preview payload");
  }
  if (
    value.last_good_import !== null &&
    !isLastImport(value.last_good_import)
  ) {
    throw new Error("Invalid last_good_import metadata");
  }
  return {
    preview: value.preview,
    last_good_import: value.last_good_import,
  };
}
