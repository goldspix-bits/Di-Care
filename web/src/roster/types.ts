import type { OpenedDraft, UnansweredCard, UnansweredFile } from "./roster.ts";
import type {
  BookingHistory,
  CommandReceipt,
  DialyzerCheck,
  CommitResult,
  FinishRequest,
  LotList,
  LotView,
  OpenedSupply,
  RosterPage,
  SerialView,
  SessionResult,
  SessionView,
  StartRequest,
  StationList,
  StationView,
  UndeliveredRequest,
} from "../generated/client.ts";
import type { LastImport, ScopedPreview } from "./contract.ts";

export type {
  BookingHistory,
  CommandReceipt,
  CommitResult,
  FinishRequest,
  LastImport,
  LotView,
  OpenedSupply,
  RosterPage,
  ScopedPreview,
  SessionResult,
  SessionView,
  StartRequest,
  StationList,
  StationView,
  UndeliveredRequest,
};

export type RosterOperations = {
  preview: (input: {
    fileName: string;
    content: string;
  }) => Promise<ScopedPreview>;
  commit: (input: {
    source_date: string;
    occurred_at: string;
    key: string;
    checksum: string;
    body: string;
  }) => Promise<CommitResult>;
  readRoster: (input: {
    service_date: string;
    cursor?: string | null;
    limit?: number;
  }) => Promise<RosterPage>;
  readStations: () => Promise<StationList>;
  start: (input: {
    session_id: string;
    key: string;
    version: number;
    body: StartRequest;
  }) => Promise<SessionResult>;
  finish: (input: {
    session_id: string;
    key: string;
    version: number;
    body: FinishRequest;
  }) => Promise<SessionResult>;
  closeUndelivered: (input: {
    booking_id: string;
    key: string;
    version: number;
    body: UndeliveredRequest;
  }) => Promise<SessionResult>;
  readReceipt: (input: { key: string }) => Promise<CommandReceipt>;
  readSerial: (input: { serial: string }) => Promise<SerialView>;
  findLots: (input: { code: string }) => Promise<LotList>;
  readHistory?: (input: { session_id: string }) => Promise<BookingHistory>;
  checkDialyzer?: (input: {
    session_id: string;
    serial: string;
  }) => Promise<DialyzerCheck>;
  createIdempotencyKey?: () => string;
  now?: () => string;
  initialServiceDate?: string;
  initialSessionId?: string;
  openScan?: (session: SessionView) => void;
  initialLastImport?: LastImport | null;
  // By session. It outlives the screen, so that nothing sent is forgotten.
  unanswered?: Map<string, UnansweredCard>;
  // The file that has no answer yet. It outlives the screen too.
  unansweredFile?: Map<string, UnansweredFile>;
  // Supplies that somebody entered as opened, by session, and did not record yet.
  openedSupplies?: Map<string, OpenedDraft>;
  // Looks again whether the water is still released. The result ends that.
  every?: (milliseconds: number, action: () => void) => () => void;
  // Whether a water reading on this tablet has not reached the server yet.
  readingsWait?: () => boolean;
  // Calls `act` after each change of what waits here, until the result is called.
  watchHere?: (act: () => void) => () => void;
  // How long the centre has to say which day it is, in milliseconds.
  patience?: number;
};
