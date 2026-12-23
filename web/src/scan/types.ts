import type {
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
} from "../generated/client.ts";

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
  readKits: () => Promise<KitList>;
  readSerial: (input: { serial: string }) => Promise<SerialView>;
  findLots: (input: { code: string }) => Promise<LotList>;
  recordUse: (input: {
    session_id: string;
    key: string;
    version: number;
    body: UseRequest;
  }) => Promise<UseResult>;
  readUse: (input: { session_id: string }) => Promise<UseView>;
  readReceipt: (input: { key: string }) => Promise<CommandReceipt>;
  createIdempotencyKey?: () => string;
  now?: () => string;
};
