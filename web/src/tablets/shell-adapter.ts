import {
  listDevices,
  readQuarantine,
  revokeDevice,
} from "../generated/client.js";
import { mountTablets } from "./tablets.js";

export function mountTabletsFromShell(
  root: HTMLElement,
  options: { csrf: () => string; me: string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const unmount = mountTablets(root, {
    me: options.me,
    listDevices: () => listDevices({ signal }),
    readQuarantine: () => readQuarantine({ signal }),
    revokeDevice: (input) =>
      revokeDevice({ ...input, csrf: options.csrf(), signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
