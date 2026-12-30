import type { ScanState } from "./scan.ts";
import type {
  ByoCheck,
  CommandReceipt,
  KitComponent,
  KitList,
  KitRecipe,
  LotList,
  LotView,
  ReplacementRequest,
  SerialView,
  UseRequest,
  UseResult,
  UseView,
} from "../generated/client.ts";

import type { SavedHere } from "../offline/offline.ts";

export type {
  ByoCheck,
  CommandReceipt,
  KitComponent,
  KitList,
  KitRecipe,
  LotList,
  LotView,
  SerialView,
  UseRequest,
  UseResult,
  UseView,
};

export type ScanOperations = {
  sessionId: string;
  sessionVersion: number;
  // The session is over, so "now" is not when the dialyzer was used.
  ended?: boolean;
  // Confirmed from a photo. Whoever records it still looks it up.
  serial?: string;
  // `copied` says that they come from the copy on this tablet, so they can be old.
  readKits: () => Promise<KitList & { copied?: boolean }>;
  readSerial: (input: {
    serial: string;
  }) => Promise<SerialView & { copied?: boolean }>;
  findLots: (input: {
    code: string;
  }) => Promise<LotList & { copied?: boolean }>;
  recordUse: (input: {
    session_id: string;
    key: string;
    version: number;
    body: UseRequest;
    // The last day on which everything in it may be used, if anything expires.
    until: string | null;
  }) => Promise<UseResult | SavedHere>;
  // Records the next dialyzer of a session. It needs the connection.
  replaceDialyzer?: (input: {
    session_id: string;
    key: string;
    version: number;
    body: ReplacementRequest;
  }) => Promise<UseResult>;
  // True while a use of this session waits on this tablet.
  waitsHere?: (session_id: string) => boolean;
  // True once the end of this session was entered on this tablet.
  endedHere?: (session_id: string) => boolean;
  // True while a use of another session with this dialyzer waits on this tablet.
  takenHere?: (serial: string, session_id: string) => boolean;
  // True if the server said something else about it since this screen looked it up.
  changedHere?: (serial: string) => boolean;
  // When it began and ended, as far as this tablet knows.
  timesOf?: (session_id: string) => {
    start: string | null;
    end: string | null;
  };
  // Whose session it is, or null if nobody here knows.
  patientOf?: (session_id: string) => string | null;
  // The day at the centre, or null if nobody here knows its zone.
  dayOf?: (moment: string) => string | null;
  watchHere?: (act: () => void) => () => void;
  readUse: (input: { session_id: string }) => Promise<UseView>;
  readReceipt: (input: { key: string }) => Promise<CommandReceipt>;
  // By session. It outlives the screen, so that nothing sent is forgotten.
  unanswered?: Map<string, ScanState>;
  createIdempotencyKey?: () => string;
  now?: () => string;
};
