import {
  listDigests,
  readCount,
  readDigest,
  readDigestPdf,
  readMetricSessions,
} from "../generated/client.js";
import { mountDigests } from "./digest.js";
import { linkedReport, reportHash } from "./link.js";

export function mountDigestsFromShell(root: HTMLElement): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const unmount = mountDigests(root, {
    linked: linkedReport(location.hash),
    link: (digest_id) =>
      history.replaceState(
        null,
        "",
        location.pathname + location.search + reportHash(digest_id),
      ),
    listDigests: () => listDigests({ signal }),
    readDigest: (input) => readDigest({ ...input, signal }),
    readPdf: (input) => readDigestPdf({ ...input, signal }),
    savePdf: (file, name) => {
      const address = URL.createObjectURL(file);
      const anchor = document.createElement("a");
      anchor.href = address;
      anchor.download = name;
      anchor.click();
      // The page keeps no copy of the document.
      setTimeout(() => URL.revokeObjectURL(address), 0);
    },
    readSessions: (input) => readMetricSessions({ ...input, signal }),
    readCount: ({ count_id }) => readCount({ count_id, signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
