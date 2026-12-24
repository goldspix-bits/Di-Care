import type { CameraTrial, CameraTrials } from "../generated/client.ts";
import { createWork } from "../shell/work.js";
import { refusal } from "../shell/words.js";

export type CameraOperations = {
  me: string;
  canSend: boolean;
  read: () => Promise<CameraTrials>;
  send: (input: {
    key: string;
    camera: string;
    taken_at: string;
    body: Blob;
  }) => Promise<{ outcome: string }>;
  createIdempotencyKey?: () => string;
  now?: () => number;
};
const OUTCOMES: Record<string, string> = {
  read: "read",
  stale: "too old, not read",
  ambiguous: "in doubt, no value kept",
  unreadable: "not readable",
  unavailable: "the reading service did not answer",
};

/** A trial of fixed cameras. Its values are compared and never used. */
export function mountCameras(
  root: HTMLElement,
  operations: CameraOperations,
): () => void {
  let trials: readonly CameraTrial[] | null = null;
  let trouble: string | null = null;
  let latest = 0;
  const work = createWork(root, {
    render,
    look,
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
    refusals: { unknown_file_type: "Choose a photo." },
  });
  const { el, mark, button, part } = work;
  work.add("trials", "dc-work-card");

  async function look(): Promise<void> {
    const mine = ++latest;
    try {
      const answer = await operations.read();
      if (work.closed() || mine !== latest) return;
      trials = answer.trials;
      trouble = null;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      trials = null;
      trouble = refusal(error) ?? "No answer.";
    }
    render();
  }

  function send(camera: string, body: Blob): void {
    const taken_at = new Date((operations.now ?? Date.now)()).toISOString();
    void work.submit("trials", async (key) => {
      const { outcome } = await operations.send({
        key,
        camera,
        taken_at,
        body,
      });
      return `Picture kept: ${OUTCOMES[outcome] ?? outcome}.`;
    });
  }

  function render(): void {
    if (work.closed()) return;
    const busy = work.busy("trials");
    part("trials", [trials, trouble, busy], (card) => {
      card.appendChild(el("h2", undefined, "Camera trial"));
      card.appendChild(
        el(
          "p",
          "dc-work-note",
          "These values are only compared. Keep writing down every reading, because no camera value counts or releases water.",
        ),
      );
      if (trouble) {
        const node = el("p", "dc-work-note dc-work-bad", trouble);
        node.setAttribute("role", "alert");
        card.appendChild(node);
      }
      work.result(card, "trials");
      card.appendChild(
        button("Look again", "look", "true", () => void look(), busy),
      );
      if (trials && !trials.length)
        card.appendChild(
          el("p", undefined, "No camera is part of the trial here."),
        );
      for (const trial of trials ?? []) {
        const row = el("div", "dc-work-item");
        mark(
          row,
          "camera",
          `${trial.camera}/${trial.exact}/${trial.compared}/${trial.images.length}`,
        );
        row.appendChild(el("h3", undefined, trial.camera));
        row.appendChild(
          el(
            "p",
            undefined,
            `Last 24 hours: ${trial.images.length} pictures, one due every ${trial.every_minutes} minutes. Nothing came ${trial.gaps.length} times.`,
          ),
        );
        row.appendChild(
          el(
            "p",
            undefined,
            trial.compared
              ? `Same as the reading by hand: ${trial.exact} of ${trial.compared}.`
              : "Nothing to compare yet. A reading by hand within half an hour is needed.",
          ),
        );
        for (const image of trial.images.slice(0, 20)) {
          const line = el(
            "p",
            undefined,
            `${new Date(image.taken_at).toLocaleString()}: ${image.value === null ? (OUTCOMES[image.outcome] ?? image.outcome) : `${image.value} ${trial.unit}`}${image.by_hand === null ? "" : `, by hand ${image.by_hand} ${trial.unit}`}`,
          );
          mark(line, "image", image.outcome);
          row.appendChild(line);
        }
        if (operations.canSend) {
          const label = el(
            "label",
            undefined,
            "Send a picture taken now",
          ) as HTMLLabelElement;
          const file = el("input") as HTMLInputElement;
          file.type = "file";
          file.accept = "image/png,image/jpeg";
          file.disabled = busy;
          mark(file, "field-camera-photo", trial.camera);
          file.addEventListener("change", () => {
            const chosen = file.files?.[0];
            if (chosen) send(trial.camera, chosen);
          });
          label.appendChild(file);
          row.appendChild(label);
        }
        card.appendChild(row);
      }
    });
  }
  render();
  void look();
  return work.close;
}
