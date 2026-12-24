import {
  changePlaceSettings,
  decidePlace,
  readPlace,
  requestPlace,
  restorePlaceSettings,
} from "../generated/client.js";
import { stepUp } from "../shell/step-up.js";
import { dress } from "./look.js";
import { mountPlaces } from "./places.js";

export function mountPlacesFromShell(
  root: HTMLElement,
  options: { csrf: () => string; me: string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const { csrf, me } = options;
  const unmount = mountPlaces(root, {
    me,
    confirm: (action, object_ref) => stepUp(csrf(), action, object_ref),
    readPlace: () => readPlace({ signal }),
    change: (input) => changePlaceSettings({ ...input, csrf: csrf(), signal }),
    restore: (input) =>
      restorePlaceSettings({ ...input, csrf: csrf(), signal }),
    requestPlace: (input) => requestPlace({ ...input, csrf: csrf(), signal }),
    decidePlace: (input) => decidePlace({ ...input, csrf: csrf(), signal }),
    wear: (look) => {
      const header = document.querySelector<HTMLElement>("header");
      if (header) dress(header, look);
    },
  });
  return () => {
    controller.abort();
    unmount();
  };
}
