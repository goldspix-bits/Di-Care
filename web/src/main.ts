import { mountBillingFromShell } from "./billing/shell-adapter.js";
import { registerShellViews } from "./shell/shell.js";

registerShellViews({
  mountRoster: (root) => {
    root.replaceChildren();
    void mountBillingFromShell;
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
