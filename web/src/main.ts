import { mountRosterFromShell } from "./roster/shell-adapter.js";
import { mountScanFromShell } from "./scan/shell-adapter.js";
import { registerShellViews } from "./shell/shell.js";

registerShellViews({
  mountRoster: mountRosterFromShell,
  mountScan: mountScanFromShell,
});
