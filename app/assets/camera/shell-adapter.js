import { readCameraTrial, sendCameraImage } from "../generated/client.js";
import { mountCameras } from "./camera.js";
export function mountCamerasFromShell(root, options) {
    const controller = new AbortController();
    const { signal } = controller;
    const unmount = mountCameras(root, {
        me: options.me,
        canSend: options.can("assist.camera.send"),
        read: () => readCameraTrial({ signal }),
        send: (input) => sendCameraImage({ ...input, csrf: options.csrf(), signal }),
    });
    return () => {
        controller.abort();
        unmount();
    };
}
