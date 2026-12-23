import { mountRoster } from "./roster.ts";
import type {
  Booking,
  BookingStatusRecord,
  LastImport,
  Preview,
  RosterOperations,
  RowError,
  ScopedPreview,
} from "./types.ts";

export const FIXTURE_SITE_CODE = "SYN_SITE";
export const FIXTURE_HEADER =
  "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code";

export const SIX_VALID_ROWS_CSV = [
  FIXTURE_HEADER,
  "B1,SYN_SITE,2026-12-19,A,P1,SYN_SERVICE,SYN_PAYER",
  "B2,SYN_SITE,2026-12-19,A,P2,SYN_SERVICE,SYN_PAYER",
  "B3,SYN_SITE,2026-12-19,B,P3,SYN_SERVICE,SYN_PAYER",
  "B4,SYN_SITE,2026-12-19,B,P4,SYN_SERVICE,SYN_PAYER",
  "B5,SYN_SITE,2026-12-19,C,P5,SYN_SERVICE,SYN_PAYER",
  "B6,SYN_SITE,2026-12-19,C,P6,SYN_SERVICE,SYN_PAYER",
].join("\n");

export const PRIOR_GOOD_IMPORT: LastImport = {
  id: "00000000-0000-0000-0000-000000000010",
  source_date: "2026-12-18",
  received_at: "2026-12-18T06:30:00Z",
  checksum: "a".repeat(64),
};

function simpleChecksum(text: string): string {
  let hash = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) {
    hash ^= text.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193);
  }
  return (hash >>> 0).toString(16).padStart(8, "0").repeat(8);
}

function makeBooking(line: number, cols: string[]): Booking {
  return {
    line,
    key: {
      operator_id: "00000000-0000-0000-0000-000000000001",
      site_id: "00000000-0000-0000-0000-000000000002",
      entity_id: "00000000-0000-0000-0000-000000000003",
      source: "register",
      source_booking_id: cols[0],
    },
    service_date: cols[2],
    shift_code: cols[3],
    patient_ref: cols[4],
    booked_service: cols[5],
    payer_code: cols[6],
  };
}

export function previewFixtureCsv(
  content: string,
  lastGoodImport: LastImport | null = PRIOR_GOOD_IMPORT,
): ScopedPreview {
  const lines = content
    .replace(/\r\n/g, "\n")
    .split("\n")
    .filter((l) => l.length > 0);
  if (lines.length === 0 || lines[0] !== FIXTURE_HEADER) {
    throw new Error("invalid_header");
  }
  if (lines.length === 1) {
    throw new Error("empty_roster");
  }

  const parsed: Booking[] = [];
  const errors: RowError[] = [];

  for (let i = 1; i < lines.length; i++) {
    const lineNum = i + 1;
    const cols = lines[i].split(",").map((c) => c.trim());
    if (cols.length !== 7) {
      errors.push({ line: lineNum, code: "invalid_column_count" });
      continue;
    }
    const [sourceId, siteCode, serviceDate] = cols;
    if (!sourceId) {
      errors.push({
        line: lineNum,
        code: "invalid_field",
        field: "source_booking_id",
      });
      continue;
    }
    if (siteCode !== FIXTURE_SITE_CODE) {
      errors.push({ line: lineNum, code: "wrong_site", field: "site_code" });
      continue;
    }
    if (!/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(serviceDate)) {
      errors.push({
        line: lineNum,
        code: "invalid_service_date",
        field: "service_date",
      });
      continue;
    }
    parsed.push(makeBooking(lineNum, cols));
  }

  const byId = new Map<string, Booking[]>();
  for (const row of parsed) {
    const group = byId.get(row.key.source_booking_id) ?? [];
    group.push(row);
    byId.set(row.key.source_booking_id, group);
  }

  const accepted: Booking[] = [];
  const duplicates: number[] = [];
  const rejected: RowError[] = [...errors];

  for (const matches of byId.values()) {
    const fingerprints = new Set(
      matches.map((m) =>
        [
          m.service_date,
          m.shift_code,
          m.patient_ref,
          m.booked_service,
          m.payer_code,
        ].join("|"),
      ),
    );
    if (fingerprints.size > 1) {
      for (const m of matches) {
        rejected.push({
          line: m.line,
          code: "conflicting_duplicate",
          field: "source_booking_id",
        });
      }
    } else {
      accepted.push(matches[0]);
      for (const dup of matches.slice(1)) {
        duplicates.push(dup.line);
      }
    }
  }

  rejected.sort((a, b) => a.line - b.line);
  duplicates.sort((a, b) => a - b);

  const preview: Preview = {
    source: "register",
    checksum: simpleChecksum(content),
    expected: lines.length - 1,
    accepted,
    duplicates,
    rejected,
  };

  return {
    preview,
    last_good_import: lastGoodImport,
  };
}

export function createRosterFixtureOperations(
  overrides: Partial<RosterOperations> = {},
): RosterOperations {
  let lastImport: LastImport | null =
    overrides.initialLastImport ?? PRIOR_GOOD_IMPORT;
  const initialStatuses: Record<string, BookingStatusRecord> = {
    B1: { readiness: "ready", abhaStatus: "missing" },
    B2: { readiness: "unknown", abhaStatus: "verified" },
    B3: { readiness: "stale", abhaStatus: "missing" },
    B4: { readiness: "held", abhaStatus: "verified" },
    B5: { readiness: "active", abhaStatus: "missing", sessionId: "SYN-SES-5" },
    B6: { readiness: "ready", abhaStatus: "verified" },
    ...overrides.initialStatuses,
  };

  return {
    initialLastImport: lastImport,
    initialStatuses,
    preview: async ({ content }) => previewFixtureCsv(content, lastImport),
    commit: async ({ preview }) => {
      lastImport = {
        id: "00000000-0000-0000-0000-000000000011",
        source_date: "2026-12-19",
        received_at: "2026-12-19T07:00:00Z",
        checksum: preview.checksum,
      };
      return {
        importBatch: lastImport,
        bookings: preview.accepted,
        statuses: initialStatuses,
      };
    },
    start: async ({ booking }) => ({
      sessionId: `SYN-SES-${booking.key.source_booking_id}`,
      status: "active",
    }),
    outcome: async ({ sessionId, outcome }) => ({
      sessionId,
      outcome,
      status: "ended",
    }),
    ...overrides,
  };
}

export function mountRosterFixture(root: HTMLElement): () => void {
  return mountRoster(root, createRosterFixtureOperations());
}
