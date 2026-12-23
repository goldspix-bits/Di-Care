import { parseScopedPreview } from "./contract.js";
import { mountRoster } from "./roster.js";
import type { CommitResult, OutcomeResult, StartResult } from "./types.js";

type ShellOperation = (...args: never[]) => Promise<unknown>;

export type ShellRosterOperations = {
  preview: (csv: string) => Promise<unknown>;
  commit: ShellOperation;
  start: ShellOperation;
  outcome: ShellOperation;
};

export function mountRosterFromShell(
  root: HTMLElement,
  operations: ShellRosterOperations,
): () => void {
  return mountRoster(root, {
    preview: async ({ content }) => {
      const raw = await operations.preview(content);
      return parseScopedPreview(raw);
    },
    commit: async () => {
      return (await operations.commit()) as CommitResult;
    },
    start: async () => {
      return (await operations.start()) as StartResult;
    },
    outcome: async () => {
      return (await operations.outcome()) as OutcomeResult;
    },
  });
}
