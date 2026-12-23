import {
  compareDay,
  readBillingReview,
  readBillingReviews,
} from "../generated/client.js";
import { mountBilling } from "./billing.js";

export function mountBillingFromShell(
  root: HTMLElement,
  options: { getCsrf: () => string; canCompare: boolean },
): () => void {
  const controller = new AbortController();
  const unmount = mountBilling(root, {
    canCompare: options.canCompare,
    readBillingReviews: ({ state, cursor, limit }) =>
      readBillingReviews({ state, cursor, limit, signal: controller.signal }),
    readBillingReview: ({ session_id }) =>
      readBillingReview({ session_id, signal: controller.signal }),
    compareDay: ({ key, service_date, occurred_at }) =>
      compareDay({
        key,
        csrf: options.getCsrf(),
        body: { service_date, occurred_at },
        signal: controller.signal,
      }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
