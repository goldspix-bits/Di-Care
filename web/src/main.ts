import { mountCountsFromShell } from "./counts/shell-adapter.js";
import { registerShellViews } from "./shell/shell.js";

registerShellViews({
  mountRoster: (root) => {
    root.replaceChildren();
    void mountCountsFromShell;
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
