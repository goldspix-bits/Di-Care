import {
  addStockItem,
  readGoodsReceipts,
  readStockItems,
  receiveGoods,
} from "../generated/client.js";
import { mountReceiving } from "./receiving.js";

export function mountReceivingFromShell(
  root: HTMLElement,
  options: { csrf: () => string; me: string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const { csrf, me } = options;
  const unmount = mountReceiving(root, {
    me,
    readItems: () => readStockItems({ signal }),
    readReceipts: () => readGoodsReceipts({ signal }),
    addItem: (input) => addStockItem({ ...input, csrf: csrf(), signal }),
    receive: (input) => receiveGoods({ ...input, csrf: csrf(), signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
