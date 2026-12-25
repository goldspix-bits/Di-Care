import { readNetwork, readNetworkCare } from "../generated/client.js";
import { mountNetwork } from "./network.js";
import type { PageOperations } from "./page.js";
import { mountClinical, mountJourney } from "./quality.js";
import {
  mountBenchmarks,
  mountExecutive,
  mountGaps,
  mountLibrary,
} from "./strategy.js";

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

type Shell = { openView?: (label: string) => boolean };
const page =
  (mount: (root: HTMLElement, operations: PageOperations) => () => void) =>
  (root: HTMLElement, shell: Shell): (() => void) => {
    const controller = new AbortController();
    const { signal } = controller;
    const unmount = mount(root, {
      read: () => readNetwork({ signal }),
      care: () => readNetworkCare({ signal }),
      open: shell.openView,
    });
    return () => {
      controller.abort();
      unmount();
    };
  };
export const mountExecutiveFromShell = page(mountExecutive);
export const mountJourneyFromShell = page(mountJourney);
export const mountClinicalFromShell = page(mountClinical);
export const mountGapsFromShell = page(mountGaps);
export const mountLibraryFromShell = page(mountLibrary);
export const mountBenchmarksFromShell = page(mountBenchmarks);
