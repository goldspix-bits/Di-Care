import {
  findLots,
  readCount,
  readVarianceCases,
  recordCount,
} from "../generated/client.js";
import { mountCounts } from "./counts.js";

export function mountCountsFromShell(
  root: HTMLElement,
  getCsrf: () => string,
): () => void {
  const controller = new AbortController();
  const unmount = mountCounts(root, {
    findLots: ({ code }) => findLots({ code, signal: controller.signal }),
    recordCount: ({ key, body }) =>
      recordCount({ key, csrf: getCsrf(), body, signal: controller.signal }),
    readCount: ({ count_id }) =>
      readCount({ count_id, signal: controller.signal }),
    readVarianceCases: ({ cursor, limit }) =>
      readVarianceCases({ cursor, limit, signal: controller.signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
