import type {
  CheckRequest,
  CheckResult,
  CloseTaskRequest,
  Fault,
  FaultRequest,
  KitRecipe,
  LoopView,
  ReadingRequest,
  ReadingResult,
  ReleaseRequest,
  ReturnRequest,
  ShiftReadiness,
  StationView,
} from "../generated/client.ts";
import type { SavedHere } from "../offline/offline.ts";

export type { Fault, KitRecipe, LoopView, ShiftReadiness, StationView };

export type CentreOperations = {
  can: (action: string) => boolean;
  // The signed-in person, offered as an owner.
  me: string;
  readStations: () => Promise<{
    stations: StationView[];
    service_date?: string | null;
  }>;
  readLoop: (input: { loop_id: string }) => Promise<LoopView>;
  readOutages: () => Promise<{ faults: Fault[] }>;
  readKits: () => Promise<{ kits: KitRecipe[] }>;
  readShift: (input: {
    service_date: string;
    shift_code: string;
    recipe_id: string | null;
  }) => Promise<ShiftReadiness>;
  recordReading: (input: {
    key: string;
    body: ReadingRequest;
  }) => Promise<ReadingResult | SavedHere>;
  openOutage: (input: {
    asset_id: string;
    key: string;
    body: FaultRequest;
  }) => Promise<unknown>;
  returnAsset: (input: {
    fault_id: string;
    key: string;
    body: ReturnRequest;
  }) => Promise<unknown>;
  releaseLoop: (input: {
    loop_id: string;
    version: number;
    key: string;
    body: ReleaseRequest;
  }) => Promise<unknown>;
  // Gives the proof of a fresh second factor, or fails.
  confirm: (action: string, object_ref: string) => Promise<string>;
  // True while this device has a reading that the server does not know.
  readingsWait?: () => boolean;
  // True while this device could lose a reading without a trace.
  noRoom?: () => boolean;
  // Calls `act` after each change of what waits here, until the result is called.
  watchHere?: (act: () => void) => () => void;
  recordShiftCheck: (input: {
    service_date: string;
    shift_code: string;
    key: string;
    body: CheckRequest;
  }) => Promise<CheckResult>;
  closeHandoverTask: (input: {
    task_id: string;
    key: string;
    body: CloseTaskRequest;
  }) => Promise<unknown>;
  createIdempotencyKey?: () => string;
  now?: () => number;
  every?: (milliseconds: number, action: () => void) => () => void;
  initialServiceDate?: string;
};
