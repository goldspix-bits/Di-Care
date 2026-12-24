import {
  decideRate,
  readRates,
  requestNewPrice,
  requestRate,
  requestRateEnd,
} from "../generated/client.js";
import { stepUp } from "../shell/step-up.js";
import { mountRates } from "./rates.js";

export function mountRatesFromShell(
  root: HTMLElement,
  options: { csrf: () => string; can: (action: string) => boolean; me: string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const { csrf, can, me } = options;
  const unmount = mountRates(root, {
    me,
    can,
    confirm: (action, object_ref) => stepUp(csrf(), action, object_ref),
    read: () => readRates({ signal }),
    add: (input) => requestRate({ ...input, csrf: csrf(), signal }),
    price: (input) => requestNewPrice({ ...input, csrf: csrf(), signal }),
    end: (input) => requestRateEnd({ ...input, csrf: csrf(), signal }),
    decide: (input) => decideRate({ ...input, csrf: csrf(), signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
