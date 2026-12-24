import {
  ApiFailure,
  enrolDevice,
  readReceipt,
  readWorkingCopy,
  syncDevice,
  type Context,
  type WorkingCopy,
} from "../generated/client.js";
import { tabletChanged, useTablet } from "./offline.js";
import { openShelf } from "./shelf.js";
import { mountStrip } from "./strip.js";
import { createTablet, type Tablet } from "./tablet.js";

const EVERY = 5_000;

export function mountTabletFromShell(
  root: HTMLElement,
  options: {
    context: Context;
    csrf: () => string;
    can: (action: string) => boolean;
    me: string;
    openScan?: (session: WorkingCopy["sessions"][number]) => void;
  },
): () => void {
  const { context, csrf, can, me } = options;
  const controller = new AbortController();
  const { signal } = controller;
  let tablet: Tablet | undefined;
  let strip: ReturnType<typeof mountStrip> | undefined;
  const patient = () => AbortSignal.any([signal, AbortSignal.timeout(20_000)]);

  async function open(): Promise<void> {
    // Browsers give a key store only to pages with a secure address.
    if (!globalThis.isSecureContext || !globalThis.indexedDB) {
      if (can("device.enrol"))
        root.textContent =
          "This browser or address cannot save entries offline. Use paper if the connection is lost.";
      return;
    }
    const shelf = await openShelf(
      `di-care/${context.operator_id}/${context.site_id}/${context.entity_id ?? "site"}`,
    );
    if (signal.aborted) {
      shelf.close();
      return;
    }
    const store = createTablet({
      shelf,
      me,
      changed: () => {
        strip?.render();
        tabletChanged();
      },
      copies: options.openScan && {
        copy: shelf.copy,
        keepCopy: shelf.keepCopy,
        fetch: (device_id) => readWorkingCopy({ device_id, signal: patient() }),
      },
      server: {
        sync: (device_id, events) =>
          syncDevice({
            device_id,
            csrf: csrf(),
            body: { events },
            signal: patient(),
          }),
        known: async (key) => {
          try {
            await readReceipt({ key, signal: patient() });
            return true;
          } catch (error) {
            if (error instanceof ApiFailure && error.status === 404)
              return false;
            throw error;
          }
        },
        enrol: async (device) => {
          await navigator.storage?.persist?.();
          return enrolDevice({
            device_id: device.device_id,
            key: device.enrol_key,
            csrf: csrf(),
            body: {
              occurred_at: device.enrol_at,
              key_ref: `browser:${device.device_id}`,
            },
            signal: patient(),
          });
        },
      },
    });
    tablet = store;
    await store.load();
    if (signal.aborted) {
      store.close();
      return;
    }
    useTablet(store);
    strip = mountStrip(root, {
      tablet: store,
      canSetUp: can("device.enrol"),
      me,
      openScan: options.openScan,
    });
    // Only somebody who may scan gets the copy.
    const work = (hurry = false): void => {
      void store.send(hurry);
      if (options.openScan) void store.refresh(hurry);
    };
    const timer = window.setInterval(() => work(), EVERY);
    for (const change of ["online", "offline"])
      window.addEventListener(change, () => work(true), { signal });
    signal.addEventListener("abort", () => window.clearInterval(timer));
    work(true);
  }
  // A manager sets the tablet up. The care team saves entries on it.
  if ((can("device.sync") || can("device.enrol")) && me)
    void open().catch(() => {
      if (!signal.aborted)
        root.textContent =
          "The offline store of this tablet did not open. Use paper if the connection is lost.";
    });

  return () => {
    controller.abort();
    useTablet(undefined);
    strip?.close();
    tablet?.close();
    root.replaceChildren();
  };
}
