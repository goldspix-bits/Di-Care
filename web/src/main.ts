import { mountRosterFromShell } from "./roster/shell-adapter.js";
import { registerShellViews } from "./shell/shell.js";

registerShellViews({
  mountRoster: mountRosterFromShell,
  mountScan: (root) => {
    const notice = root.ownerDocument.createElement("p");
    notice.setAttribute("role", "status");
    notice.textContent =
      "Scanning is not available yet.";
    root.replaceChildren(notice);
    return () => {
      root.replaceChildren();
    };
  },
});
