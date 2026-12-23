import { mountRosterFromShell } from "./roster/shell-adapter.js";
import { registerShellViews } from "./shell/shell.js";

registerShellViews({
  mountRoster: mountRosterFromShell,
  mountScan: (root) => {
    const notice = root.ownerDocument.createElement("p");
    notice.setAttribute("role", "status");
    notice.textContent =
      "Chairside scan view is not yet enabled until the backend contract is available.";
    root.replaceChildren(notice);
    return () => {
      root.replaceChildren();
    };
  },
});
