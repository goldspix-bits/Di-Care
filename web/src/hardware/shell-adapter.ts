import {
  acknowledgeFault,
  closeFault,
  readHardware,
  registerHardware,
  reportFault,
  sendReplacement,
  settleFaulty,
} from "../generated/client.js";
import { mountHardware } from "./hardware.js";

export function mountHardwareFromShell(
  root: HTMLElement,
  options: { csrf: () => string; can: (action: string) => boolean; me: string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const { csrf, can, me } = options;
  const unmount = mountHardware(root, {
    me,
    can,
    read: () => readHardware({ signal }),
    register: (input) => registerHardware({ ...input, csrf: csrf(), signal }),
    report: (input) => reportFault({ ...input, csrf: csrf(), signal }),
    acknowledge: (input) =>
      acknowledgeFault({ ...input, csrf: csrf(), signal }),
    replace: (input) => sendReplacement({ ...input, csrf: csrf(), signal }),
    close: (input) => closeFault({ ...input, csrf: csrf(), signal }),
    settle: (input) => settleFaulty({ ...input, csrf: csrf(), signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
