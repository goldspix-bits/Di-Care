import { mountScanFromShell } from "./scan/shell-adapter.js";
import { registerShellViews } from "./shell/shell.js";

registerShellViews({
  mountRoster: (root) => {
    const notice = root.ownerDocument.createElement("p");
    notice.setAttribute("role", "status");
    notice.textContent =
      "Use the U2 roster branch (helium/u2-roster-c2) for roster operations.";
    root.replaceChildren(notice);
    return () => {
      root.replaceChildren();
    };
  },
  mountScan: mountScanFromShell,
});
