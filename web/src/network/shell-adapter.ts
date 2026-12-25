import { readNetwork } from "../generated/client.js";
import { mountNetwork } from "./network.js";

export function mountNetworkFromShell(root: HTMLElement): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const unmount = mountNetwork(root, {
    read: () => readNetwork({ signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
