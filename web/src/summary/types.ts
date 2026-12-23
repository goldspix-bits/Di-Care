import type { MetricRun, SummaryResult } from "../generated/client.ts";

export type { MetricRun, SummaryResult };

export type SummaryOperations = {
  readMetricWeek: (input: { week_start: string }) => Promise<MetricRun>;
  readSummary: (input: { run_id: string }) => Promise<SummaryResult>;
  readSummaryPdf: (input: { run_id: string }) => Promise<Blob>;
  initialWeekStart?: string;
};
