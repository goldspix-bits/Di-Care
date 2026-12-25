import {
  findNetworkLot,
  readNetwork,
  readNetworkCare,
  readNetworkMoney,
  readNetworkSupply,
} from "../generated/client.js";
import { mountOneCentre } from "./centre.js";
import { mountFinance } from "./finance.js";
import { mountNetwork } from "./network.js";
import type { PageOperations } from "./page.js";
import { mountClinical, mountJourney } from "./quality.js";
import {
  mountBenchmarks,
  mountExecutive,
  mountGaps,
  mountLibrary,
} from "./strategy.js";
import { mountSupply } from "./supply.js";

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
  (
    mount: (root: HTMLElement, operations: PageOperations) => () => void,
    paid = false,
  ) =>
  (root: HTMLElement, shell: Shell): (() => void) => {
    const controller = new AbortController();
    const { signal } = controller;
    const unmount = mount(root, {
      read: () => readNetwork({ signal }),
      care: () => readNetworkCare({ signal }),
      supply: () => readNetworkSupply({ signal }),
      money: paid ? () => readNetworkMoney({ signal }) : undefined,
      lot: (lot_code) => findNetworkLot({ lot_code, signal }),
      open: shell.openView,
    });
    return () => {
      controller.abort();
      unmount();
    };
  };
export const mountOneCentreFromShell = page(mountOneCentre);
export const mountFinanceFromShell = page(mountFinance, true);
export const mountSupplyFromShell = page(mountSupply);
export const mountExecutiveFromShell = page(mountExecutive);
export const mountJourneyFromShell = page(mountJourney);
export const mountClinicalFromShell = page(mountClinical);
export const mountGapsFromShell = page(mountGaps);
export const mountLibraryFromShell = page(mountLibrary);
export const mountBenchmarksFromShell = page(mountBenchmarks);
