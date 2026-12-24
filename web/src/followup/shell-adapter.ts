import {
  listFollowUps,
  openIncident,
  planFollowUp,
  readIncident,
  readRoster,
  readSession,
  resolveFollowUp,
} from "../generated/client.js";
import { mountFollowUps } from "./followup.js";

export function mountFollowUpsFromShell(
  root: HTMLElement,
  options: { csrf: () => string; can: (action: string) => boolean; me: string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const { csrf, can, me } = options;
  const unmount = mountFollowUps(root, {
    can,
    me,
    listFollowUps: () => listFollowUps({ signal }),
    readIncident: ({ incident_id }) => readIncident({ incident_id, signal }),
    readSession: ({ session_id }) => readSession({ session_id, signal }),
    readRoster: (input) => readRoster({ ...input, signal }),
    openIncident: (input) => openIncident({ ...input, csrf: csrf(), signal }),
    planFollowUp: (input) => planFollowUp({ ...input, csrf: csrf(), signal }),
    resolveFollowUp: (input) =>
      resolveFollowUp({ ...input, csrf: csrf(), signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
