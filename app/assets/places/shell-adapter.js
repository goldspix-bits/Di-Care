import { changePlaceSettings, chooseUsageReporting, decidePlace, readPlace, readUsageReporting, requestPlace, restorePlaceSettings, } from "../generated/client.js";
import { stepUp } from "../shell/step-up.js";
import { dress } from "./look.js";
import { mountUsage } from "../usage/usage.js";
import { mountPlaces } from "./places.js";
export function mountPlacesFromShell(root, options) {
    const controller = new AbortController();
    const { signal } = controller;
    const { csrf, me } = options;
    const place = document.createElement("div");
    const usage = document.createElement("div");
    root.appendChild(place);
    root.appendChild(usage);
    const unmount = mountPlaces(place, {
        me,
        confirm: (action, object_ref) => stepUp(csrf(), action, object_ref),
        readPlace: () => readPlace({ signal }),
        change: (input) => changePlaceSettings({ ...input, csrf: csrf(), signal }),
        restore: (input) => restorePlaceSettings({ ...input, csrf: csrf(), signal }),
        requestPlace: (input) => requestPlace({ ...input, csrf: csrf(), signal }),
        decidePlace: (input) => decidePlace({ ...input, csrf: csrf(), signal }),
        wear: (look) => {
            const header = document.querySelector("header");
            if (header)
                dress(header, look);
        },
    });
    const unmountUsage = mountUsage(usage, {
        me,
        read: () => readUsageReporting({ signal }),
        choose: (input) => chooseUsageReporting({ ...input, csrf: csrf(), signal }),
    });
    return () => {
        controller.abort();
        unmountUsage();
        unmount();
    };
}
