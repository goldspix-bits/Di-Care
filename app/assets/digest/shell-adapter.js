import { decideBriefing, draftBriefing, listDigests, readBriefing, readCount, readDigest, readDigestPdf, readMetricSessions, } from "../generated/client.js";
import { mountBriefing } from "./briefing.js";
import { mountDigests } from "./digest.js";
import { linkedReport, reportHash } from "./link.js";
export function mountDigestsFromShell(root, options) {
    const controller = new AbortController();
    const { signal } = controller;
    const above = document.createElement("div");
    const below = document.createElement("div");
    root.replaceChildren(above, below);
    let close;
    const unmount = mountDigests(below, {
        shown: (digest_id) => {
            close?.();
            above.replaceChildren();
            close =
                digest_id && options
                    ? mountBriefing(above, {
                        me: options.me,
                        digest_id,
                        canDecide: options.can("assist.briefing.decide"),
                        read: () => readBriefing({ digest_id, signal }),
                        draft: (input) => draftBriefing({
                            ...input,
                            digest_id,
                            csrf: options.csrf(),
                            signal,
                        }),
                        decide: (input) => decideBriefing({ ...input, csrf: options.csrf(), signal }),
                    })
                    : undefined;
        },
        linked: linkedReport(location.hash),
        link: (digest_id) => history.replaceState(null, "", location.pathname + location.search + reportHash(digest_id)),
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
        close?.();
        unmount();
    };
}
