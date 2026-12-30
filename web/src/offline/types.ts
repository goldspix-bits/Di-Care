import type {
  DeviceEvent,
  EventResult,
  FinishRequest,
  PaperRequest,
  WorkingCopy,
} from "../generated/client.ts";

export type SyncBody = Extract<
  DeviceEvent["body"],
  { kind: "use" | "reading" }
>;
// These have a route of their own, and go out in their turn.
export type OwnBody =
  | { kind: "paper"; session_id: string; request: PaperRequest }
  | {
      kind: "finish";
      session_id: string;
      version: number;
      request: FinishRequest;
    };
export type EntryBody = SyncBody | OwnBody;
// What only the author may see. It is encrypted before it is stored.
export type Entry = {
  recorded_by: string;
  saved_at: string;
  body: EntryBody;
  // Its row says whether it went out. An entry of an older version does not have this.
  counted?: true;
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
  // A manager stopped it, and the server said so.
  stopped?: true;
};

/** Storage of one tablet at one site. Each call has ended safely once it returns. */
export type Shelf = {
  device: () => Promise<Device | null>;
  // Keeps the first device, if another tab was faster.
  begin: (device: Device) => Promise<Device>;
  enrolled: () => Promise<void>;
  stopped?: () => Promise<void>;
  // Gives the next sequence and saves the entry, both or neither.
  add: (row: Omit<Row, "sequence" | "status" | "reason">) => Promise<void>;
  rows: () => Promise<Row[]>;
  // Without a status it still waits.
  settle: (
    event_id: string,
    status: string | null,
    reason: string,
  ) => Promise<void>;
  remove: (event_id: string) => Promise<void>;
  close: () => void;
};
export type Sealed = Pick<Row, "iv" | "data">;
/** What a scan needs while there is no connection, encrypted like an entry. */
export type CopyShelf = {
  copy: () => Promise<Sealed | null>;
  keepCopy: (copy: Sealed | null) => Promise<void>;
  // What was learned since, and stays without it.
  facts: () => Promise<Sealed | null>;
  keepFacts: (facts: Sealed | null) => Promise<void>;
  // Before a list is asked for. It stays the same until the server refuses one.
  ask: () => Promise<string>;
  asked: () => Promise<string | null>;
  // Removes the list and what `ask` gave, also from a full storage.
  forget: () => Promise<void>;
};
/** What the server said about one dialyzer since the copy. Null: ask it again. */
export type Correction = {
  serial: string;
  view: WorkingCopy["serials"][number] | null;
  at: number;
};
export type Told = {
  session_id: string;
  started_at?: string | null;
  ended_at?: string | null;
  // Ends that went out from this tablet, until the server gives one or refuses them.
  sent?: { key: string; at: string }[];
};
export type KeptCopy = WorkingCopy & {
  corrected?: Correction[];
  // Treatments whose dialyzer is on record since the copy.
  used?: { session_id: string; at: number }[];
  // What the server said about the times of treatments.
  told?: (Told & { at: number })[];
  // There is no list yet, only corrections for the one that comes.
  none?: true;
  // The turn of the last change, and of the list itself. Each change has a higher one.
  turn?: number;
  kept_at?: number;
};
/** A dialyzer as somebody saw it on the screen, and the turn from before they asked. */
export type Looked = { view: WorkingCopy["serials"][number]; at: number };
// Only for people who scan.
export type Copies = CopyShelf & {
  fetch: (device_id: string) => Promise<WorkingCopy>;
};

export type Seen = Entry & Pick<Row, "event_id" | "status" | "reason">;
export type TabletView = {
  // Null while nobody has set this tablet up.
  enrolled: boolean | null;
  // A manager stopped it. It saves and sends nothing any more.
  stopped?: true;
  reached: boolean;
  waiting: Seen[];
  attention: Seen[];
  others: number;
  otherReadings: number;
  // Rows that this key cannot open.
  unreadable: number;
  // Readings of anybody that the server did not count, until their author settles them.
  uncounted?: number;
  refused: string | null;
  device_id: string | null;
  // Since when the copy for a scan is unchanged, and which sessions it offers.
  copied: string | null;
  complete: boolean;
  running: WorkingCopy["sessions"];
  // Booked sessions that nobody entered from paper on this tablet.
  booked?: NonNullable<WorkingCopy["booked"]>;
  // Running sessions whose end is not saved here.
  open?: WorkingCopy["sessions"];
  stations?: string[];
  meters?: NonNullable<WorkingCopy["meters"]>;
  // Since when the oldest entry here waits, whoever made it.
  since?: string | null;
  // Free storage in bytes, if the browser tells.
  free?: number | null;
};
export type Server = {
  sync: (
    device_id: string,
    events: DeviceEvent[],
  ) => Promise<{ results: EventResult[] }>;
  own?: (key: string, body: OwnBody) => Promise<unknown>;
  // For a use or a reading, `sync` says accepted only if the server has this content.
  // Then a receipt, which only names a key, decides nothing about them.
  compares?: true;
  // True if a command with this key was carried out.
  known: (key: string) => Promise<boolean>;
  enrol: (device: Device) => Promise<unknown>;
};
