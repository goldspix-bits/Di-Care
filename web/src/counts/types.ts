import type {
  CasePage,
  CountLine,
  CountRequest,
  CountResult,
  CountView,
  LotList,
  LotView,
  VarianceCase,
} from "../generated/client.ts";

export type {
  CasePage,
  CountLine,
  CountRequest,
  CountResult,
  CountView,
  LotList,
  LotView,
  VarianceCase,
};

export type CountsOperations = {
  findLots: (input: { code: string }) => Promise<LotList>;
  recordCount: (input: {
    key: string;
    body: CountRequest;
  }) => Promise<CountResult>;
  readCount: (input: { count_id: string }) => Promise<CountView>;
  readVarianceCases: (input: {
    cursor?: string | null;
    limit?: number;
  }) => Promise<CasePage>;
  createIdempotencyKey?: () => string;
  now?: () => string;
};
