import { askQuestion } from "../generated/client.js";
import { mountQuestions } from "./questions.js";

export function mountQuestionsFromShell(
  root: HTMLElement,
  options: {
    csrf: () => string;
    me: string;
    openView?: (label: string) => boolean;
  },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const unmount = mountQuestions(root, {
    me: options.me,
    ask: (body) => askQuestion({ body, csrf: options.csrf(), signal }),
    open: (screen) => options.openView?.(screen) ?? false,
  });
  return () => {
    controller.abort();
    unmount();
  };
}
