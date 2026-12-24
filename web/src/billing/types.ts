import type { Review, ReviewDetail, ReviewPage } from "../generated/client.ts";

export type { Review, ReviewDetail, ReviewPage };

export type ReviewStateFilter =
  | ""
  | "pending"
  | "overdue"
  | "matched"
  | "mismatch"
  | "unavailable";

export type BillingOperations = {
  readBillingReviews: (input: {
    state?:
      | "pending"
      | "overdue"
      | "matched"
      | "mismatch"
      | "unavailable"
      | null;
    cursor?: string | null;
    limit?: number;
  }) => Promise<ReviewPage>;
  readBillingReview: (input: { session_id: string }) => Promise<ReviewDetail>;
  compareDay?: (input: {
    key: string;
    service_date: string;
    occurred_at: string;
  }) => Promise<unknown>;
  canCompare?: boolean;
  createIdempotencyKey?: () => string;
  now?: () => string;
  initialServiceDate?: string;
};
