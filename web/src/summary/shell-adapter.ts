import {
  readMetricWeek,
  readSummary,
  readSummaryPdf,
} from "../generated/client.js";
import { mountSummary } from "./summary.js";

export function mountSummaryFromShell(root: HTMLElement): () => void {
  const controller = new AbortController();
  const unmount = mountSummary(root, {
    readMetricWeek: ({ week_start }) =>
      readMetricWeek({ week_start, signal: controller.signal }),
    readSummary: ({ run_id }) =>
      readSummary({ run_id, signal: controller.signal }),
    readSummaryPdf: ({ run_id }) =>
      readSummaryPdf({ run_id, signal: controller.signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
