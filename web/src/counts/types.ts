import type {
  AdjustmentList,
  AdjustmentRequest,
  CasePage,
  CountRequest,
  CountResult,
  CountView,
  DecisionRequest,
  LotList,
} from "../generated/client.ts";

export type {
  Adjustment,
  CountView,
  LotView,
  VarianceCase,
} from "../generated/client.ts";

export type CountsOperations = {
  can: (action: string) => boolean;
  me: string;
  // Gives the proof of a fresh second factor, or fails.
  confirm: (action: string, object_ref: string) => Promise<string>;
  findLots: (input: { code: string }) => Promise<LotList>;
  recordCount: (input: {
    key: string;
    body: CountRequest;
  }) => Promise<CountResult>;
  readCount: (input: { count_id: string }) => Promise<CountView>;
  readVarianceCases: (input: {
    cursor: string | null;
    limit: number;
  }) => Promise<CasePage>;
  listAdjustments: (input: {
    case_id: string | null;
  }) => Promise<AdjustmentList>;
  // Posted corrections that can still be taken back, the newest first.
  listReversible: () => Promise<AdjustmentList>;
  requestAdjustment: (input: {
    case_id: string;
    key: string;
    body: AdjustmentRequest;
  }) => Promise<unknown>;
  requestReversal: (input: {
    adjustment_id: string;
    key: string;
    body: AdjustmentRequest;
  }) => Promise<unknown>;
  decideAdjustment: (input: {
    adjustment_id: string;
    key: string;
    body: DecisionRequest;
  }) => Promise<unknown>;
  createIdempotencyKey?: () => string;
  now?: () => number;
};
