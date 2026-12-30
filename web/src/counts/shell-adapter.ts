import {
  decideAdjustment,
  findLots,
  listAdjustments,
  listReversible,
  readCount,
  readVarianceCases,
  recordCount,
  requestAdjustment,
  requestReversal,
} from "../generated/client.js";
import { stepUp } from "../shell/step-up.js";
import { mountCounts } from "./counts.js";

export function mountCountsFromShell(
  root: HTMLElement,
  options: { csrf: () => string; can: (action: string) => boolean; me: string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const { csrf, can, me } = options;
  const unmount = mountCounts(root, {
    can,
    me,
    confirm: (action, object_ref) => stepUp(csrf(), action, object_ref),
    findLots: (input) => findLots({ ...input, signal }),
    recordCount: (input) => recordCount({ ...input, csrf: csrf(), signal }),
    readCount: (input) => readCount({ ...input, signal }),
    readVarianceCases: (input) => readVarianceCases({ ...input, signal }),
    listAdjustments: (input) => listAdjustments({ ...input, signal }),
    listReversible: () => listReversible({ signal }),
    requestAdjustment: (input) =>
      requestAdjustment({ ...input, csrf: csrf(), signal }),
    requestReversal: (input) =>
      requestReversal({ ...input, csrf: csrf(), signal }),
    decideAdjustment: (input) =>
      decideAdjustment({ ...input, csrf: csrf(), signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
