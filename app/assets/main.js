import { mountAuditFromShell } from "./audit/shell-adapter.js";
import { mountMonthlyFromShell } from "./monthly/shell-adapter.js";
import { mountBenchmarksFromShell, mountFinanceFromShell, mountClinicalFromShell, mountExecutiveFromShell, mountGapsFromShell, mountJourneyFromShell, mountLibraryFromShell, mountNetworkFromShell, mountOneCentreFromShell, mountSupplyFromShell, } from "./network/shell-adapter.js";
import { mountBillingFromShell } from "./billing/shell-adapter.js";
import { mountCentreFromShell } from "./centre/shell-adapter.js";
import { mountCountsFromShell } from "./counts/shell-adapter.js";
import { mountDigestsFromShell } from "./digest/shell-adapter.js";
import { mountPaperFromShell } from "./downtime/shell-adapter.js";
import { mountFollowUpsFromShell } from "./followup/shell-adapter.js";
import { mountExpensesFromShell } from "./expenses/shell-adapter.js";
import { mountInvoicesFromShell } from "./invoices/shell-adapter.js";
import { mountRehearsalFromShell } from "./rehearsal/shell-adapter.js";
import { mountSchemeFromShell } from "./scheme/shell-adapter.js";
import { mountPhonesFromShell, mountPhotosFromShell, } from "./photos/shell-adapter.js";
import { mountCamerasFromShell } from "./camera/shell-adapter.js";
import { mountQuestionsFromShell } from "./questions/shell-adapter.js";
import { mountHardwareFromShell } from "./hardware/shell-adapter.js";
import { mountMovesFromShell } from "./moves/shell-adapter.js";
import { mountOpeningFromShell } from "./opening/shell-adapter.js";
import { mountWalkInsFromShell } from "./walkins/shell-adapter.js";
import { mountWarehouseFromShell } from "./warehouse/shell-adapter.js";
import { mountTabletFromShell } from "./offline/shell-adapter.js";
import { mountPeopleFromShell } from "./people/shell-adapter.js";
import { mountReuseFromShell } from "./reuse/shell-adapter.js";
import { mountPlacesFromShell } from "./places/shell-adapter.js";
import { mountRatesFromShell } from "./rates/shell-adapter.js";
import { mountReceivingFromShell } from "./receiving/shell-adapter.js";
import { mountRosterFromShell } from "./roster/shell-adapter.js";
import { mountScanFromShell } from "./scan/shell-adapter.js";
import { mountTabletsFromShell } from "./tablets/shell-adapter.js";
import { registerShellViews } from "./shell/shell.js";
registerShellViews({
    mountRoster: mountRosterFromShell,
    mountScan: mountScanFromShell,
    mountBilling: mountBillingFromShell,
    mountCentre: mountCentreFromShell,
    mountCounts: mountCountsFromShell,
    mountReceiving: mountReceivingFromShell,
    mountOpening: mountOpeningFromShell,
    mountWarehouse: mountWarehouseFromShell,
    mountMoves: mountMovesFromShell,
    mountWalkIns: mountWalkInsFromShell,
    mountPaper: mountPaperFromShell,
    mountHardware: mountHardwareFromShell,
    mountRates: mountRatesFromShell,
    mountInvoices: mountInvoicesFromShell,
    mountExpenses: mountExpensesFromShell,
    mountPhotos: mountPhotosFromShell,
    mountPhones: mountPhonesFromShell,
    mountQuestions: mountQuestionsFromShell,
    mountCameras: mountCamerasFromShell,
    mountScheme: mountSchemeFromShell,
    mountRehearsal: mountRehearsalFromShell,
    mountAudit: mountAuditFromShell,
    mountNetwork: mountNetworkFromShell,
    mountOneCentre: mountOneCentreFromShell,
    mountFinance: mountFinanceFromShell,
    mountSupply: mountSupplyFromShell,
    mountExecutive: mountExecutiveFromShell,
    mountJourney: mountJourneyFromShell,
    mountClinical: mountClinicalFromShell,
    mountGaps: mountGapsFromShell,
    mountLibrary: mountLibraryFromShell,
    mountBenchmarks: mountBenchmarksFromShell,
    mountMonthly: mountMonthlyFromShell,
    mountPeople: mountPeopleFromShell,
    mountReuse: mountReuseFromShell,
    mountPlaces: mountPlacesFromShell,
    mountFollowUps: mountFollowUpsFromShell,
    mountDigests: mountDigestsFromShell,
    mountTablet: mountTabletFromShell,
    mountTablets: mountTabletsFromShell,
});
