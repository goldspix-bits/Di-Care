import { readCameraTrial, sendCameraImage } from "../generated/client.js";
import { mountCameras } from "./camera.js";

export function mountCamerasFromShell(
  root: HTMLElement,
  options: { csrf: () => string; can: (action: string) => boolean; me: string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const unmount = mountCameras(root, {
    me: options.me,
    canSend: options.can("assist.camera.send"),
    read: () => readCameraTrial({ signal }),
    send: (input) =>
      sendCameraImage({ ...input, csrf: options.csrf(), signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
