import {
  decideExpense,
  keepEvidence,
  listExpenseDetails,
  listExpenses,
  readBillPhoto,
  readEvidence,
  requestExpense,
  requestExpenseReversal,
  reviewPhoto,
} from "../generated/client.js";
import { stepUp } from "../shell/step-up.js";
import { mountExpenses } from "./expenses.js";
import { shrink } from "./photo.js";

export function mountExpensesFromShell(
  root: HTMLElement,
  options: { csrf: () => string; can: (action: string) => boolean; me: string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const { csrf, can, me } = options;
  const unmount = mountExpenses(root, {
    me,
    can,
    shrink,
    confirm: (action, object_ref) => stepUp(csrf(), action, object_ref),
    read: async () => {
      const [{ expenses }, { details }] = await Promise.all([
        listExpenses({ signal }),
        listExpenseDetails({ signal }),
      ]);
      return { expenses, details };
    },
    keep: (input) => keepEvidence({ ...input, csrf: csrf(), signal }),
    show: async (evidence_id) =>
      URL.createObjectURL(await readEvidence({ evidence_id, signal })),
    propose: (input) => readBillPhoto({ ...input, csrf: csrf(), signal }),
    confirmed: (input) => reviewPhoto({ ...input, csrf: csrf(), signal }),
    hide: (url) => URL.revokeObjectURL(url),
    request: (input) => requestExpense({ ...input, csrf: csrf(), signal }),
    undo: (input) => requestExpenseReversal({ ...input, csrf: csrf(), signal }),
    decide: (input) => decideExpense({ ...input, csrf: csrf(), signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
