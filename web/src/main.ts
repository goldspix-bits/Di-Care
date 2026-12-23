import { mountRosterFromShell } from "./roster/shell-adapter.js";
import { registerShellViews } from "./shell/shell.js";

registerShellViews({
  mountRoster: mountRosterFromShell,
  mountScan: (root) => {
    const notice = root.ownerDocument.createElement("p");
    notice.setAttribute("role", "status");
    notice.textContent =
      "Chairside scan view will be enabled once the S2 backend contract is published.";
    root.replaceChildren(notice);
    return () => {
      root.replaceChildren();
    };
  },
});
