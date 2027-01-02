import { readPaperEntries, reviewPaperEntry } from "../generated/client.js";
import { mountPaper } from "./paper.js";
export function mountPaperFromShell(root, options) {
    const controller = new AbortController();
    const { signal } = controller;
    const { csrf, can, me } = options;
    const unmount = mountPaper(root, {
        me,
        canReview: can("downtime.review"),
        read: () => readPaperEntries({ signal }),
        review: (input) => reviewPaperEntry({ ...input, csrf: csrf(), signal }),
    });
    return () => {
        controller.abort();
        unmount();
    };
}
