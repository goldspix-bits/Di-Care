import {
  readAvailability,
  readLabel,
  readSupplierReturns,
  reprintLabel,
  returnGoods,
} from "../generated/client.js";
import { mountWarehouse } from "./warehouse.js";

export function mountWarehouseFromShell(
  root: HTMLElement,
  options: { csrf: () => string; me: string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const { csrf, me } = options;
  const unmount = mountWarehouse(root, {
    me,
    readStock: () => readAvailability({ signal }),
    readReturns: () => readSupplierReturns({ signal }),
    readLabel: (input) => readLabel({ ...input, signal }),
    reprint: (input) => reprintLabel({ ...input, csrf: csrf(), signal }),
    returnGoods: (input) => returnGoods({ ...input, csrf: csrf(), signal }),
    print: () => window.print(),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
