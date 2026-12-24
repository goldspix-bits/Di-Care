import type { DeviceEvent, EventResult } from "../generated/client.ts";

export type EntryBody = Extract<
  DeviceEvent["body"],
  { kind: "use" | "reading" }
>;
// What only the author may see. It is encrypted before it is stored.
export type Entry = {
  recorded_by: string;
  saved_at: string;
  body: EntryBody;
};
export type Row = {
  sequence: number;
  event_id: string;
  iv: Uint8Array<ArrayBuffer>;
  data: ArrayBuffer;
  // Set once the server, or this tablet, has said that a person has to look.
  status: string | null;
  reason: string | null;
};
export type Device = {
  device_id: string;
  key: CryptoKey;
  // The request that registers this tablet. A repeat has to be identical.
  enrol_key: string;
  enrol_at: string;
  enrolled: boolean;
};

/** Storage of one tablet at one site. Each call has ended safely once it returns. */
export type Shelf = {
  device: () => Promise<Device | null>;
  // Keeps the first device, if another tab was faster.
  begin: (device: Device) => Promise<Device>;
  enrolled: () => Promise<void>;
  // Gives the next sequence and saves the entry, both or neither.
  add: (row: Omit<Row, "sequence" | "status" | "reason">) => Promise<void>;
  rows: () => Promise<Row[]>;
  settle: (event_id: string, status: string, reason: string) => Promise<void>;
  remove: (event_id: string) => Promise<void>;
  close: () => void;
};

export type Seen = Entry & Pick<Row, "event_id" | "status" | "reason">;
export type TabletView = {
  // Null while nobody has set this tablet up.
  enrolled: boolean | null;
  reached: boolean;
  waiting: Seen[];
  attention: Seen[];
  others: number;
  otherReadings: number;
  // Rows that this key cannot open.
  unreadable: number;
  refused: string | null;
};
export type Server = {
  sync: (
    device_id: string,
    events: DeviceEvent[],
  ) => Promise<{ results: EventResult[] }>;
  // True if a command with this key was carried out.
  known: (key: string) => Promise<boolean>;
  enrol: (device: Device) => Promise<unknown>;
};
