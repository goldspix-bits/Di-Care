import {
  closeHandoverTask,
  openOutage,
  readKits,
  readLoop,
  readOutages,
  readShift,
  readStations,
  recordReading,
  recordShiftCheck,
  releaseLoop,
  returnAsset,
} from "../generated/client.js";
import {
  noRoom,
  readingsWait,
  sendOrSave,
  sendReadingsFirst,
  watchTablet,
} from "../offline/offline.js";
import { stepUp } from "../shell/step-up.js";
import { mountCentre } from "./centre.js";

export function mountCentreFromShell(
  root: HTMLElement,
  options: { csrf: () => string; can: (action: string) => boolean; me: string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const { csrf, can, me } = options;
  const unmount = mountCentre(root, {
    can,
    me,
    readStations: () => readStations({ signal }),
    readLoop: (input) => readLoop({ ...input, signal }),
    readOutages: () => readOutages({ signal }),
    readKits: () => readKits({ signal }),
    readShift: (input) => readShift({ ...input, signal }),
    recordReading: ({ key, body }) => {
      const token = csrf();
      return sendOrSave(
        key,
        { kind: "reading", request: body },
        (until) => recordReading({ key, body, csrf: token, signal: until }),
        signal,
      );
    },
    openOutage: (input) => openOutage({ ...input, csrf: csrf(), signal }),
    returnAsset: ({ body, ...input }) =>
      returnAsset({ ...input, body, csrf: csrf(), signal }),
    releaseLoop: async (input) => {
      await sendReadingsFirst();
      return releaseLoop({ ...input, csrf: csrf(), signal });
    },
    confirm: (action, object_ref) => stepUp(csrf(), action, object_ref),
    noRoom,
    readingsWait,
    watchHere: watchTablet,
    recordShiftCheck: (input) =>
      recordShiftCheck({ ...input, csrf: csrf(), signal }),
    closeHandoverTask: (input) =>
      closeHandoverTask({ ...input, csrf: csrf(), signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
