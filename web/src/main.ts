import { registerShellViews } from "./shell/shell.js";
import { mountSummaryFromShell } from "./summary/shell-adapter.js";

registerShellViews({
  mountRoster: (root) => {
    root.replaceChildren();
    void mountSummaryFromShell;
    return () => {
      root.replaceChildren();
    };
  },
  mountScan: (root) => {
    root.replaceChildren();
    return () => {
      root.replaceChildren();
    };
  },
});
