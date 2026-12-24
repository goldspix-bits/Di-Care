import { ApiFailure, apiPost } from "../generated/client.js";

const WAIT = 120_000;

/**
 * Ask for the second factor for one action on one object, in the provider's own
 * window. Call it directly from a click, or the browser blocks the window.
 */
export async function stepUp(
  csrf: string,
  action: string,
  object_ref: string,
): Promise<string> {
  const popup = window.open(
    "about:blank",
    "di-care-step-up",
    "popup,width=540,height=720",
  );
  if (!popup) throw new Error("The window was blocked");
  try {
    const { location: provider } = await apiPost<{ location: string }>(
      "/api/v1/auth/step-up",
      csrf,
      JSON.stringify({ action, object_ref }),
      "application/json",
    );
    popup.location.href = provider;
    const deadline = Date.now() + WAIT;
    while (Date.now() < deadline && !popup.closed) {
      await new Promise((resolve) => setTimeout(resolve, 150));
      let answer: string | null = null;
      try {
        if (
          popup.location.origin === location.origin &&
          popup.location.pathname === "/callback" &&
          popup.document.readyState === "complete"
        )
          answer = popup.document.body.textContent;
      } catch {
        // The provider's page is not ours to read.
      }
      if (!answer) continue;
      const found = JSON.parse(answer) as {
        proof_id?: unknown;
        code?: unknown;
      };
      if (typeof found.proof_id === "string") return found.proof_id;
      throw new ApiFailure(403, null);
    }
    throw new Error("The second factor was not confirmed");
  } finally {
    popup.close();
  }
}
