import {
  postOpeningCount,
  readOpeningCounts,
  readStockItems,
  recordOpeningCount,
  signOpeningCount,
} from "../generated/client.js";
import { stepUp } from "../shell/step-up.js";
import { mountOpening } from "./opening.js";

export function mountOpeningFromShell(
  root: HTMLElement,
  options: { csrf: () => string; can: (action: string) => boolean; me: string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const { csrf, can, me } = options;
  const unmount = mountOpening(root, {
    me,
    can,
    confirm: (action, object_ref) => stepUp(csrf(), action, object_ref),
    readItems: () => readStockItems({ signal }),
    readCounts: () => readOpeningCounts({ signal }),
    record: (input) => recordOpeningCount({ ...input, csrf: csrf(), signal }),
    sign: (input) => signOpeningCount({ ...input, csrf: csrf(), signal }),
    post: (input) => postOpeningCount({ ...input, csrf: csrf(), signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
