/**
 * screen-loaders.ts — the ONE screenKey → page-chunk loader registry (ENG-09).
 *
 * Every routed screen whose page is not part of the shell is a lazy chunk, and its loader is declared here ONCE,
 * keyed by the screen key of screens.ts (the route). App.tsx builds its React.lazy pages from this table, the
 * workbench prefetch warms a workbench's sibling tabs through it, and the idle warm-up walks it — so a chunk is
 * requested at most once (the loader's promise is kept) whichever of the three asks first.
 *
 * In the SHELL (the entry chunk), never here: My Workspace (`home`, RoleDashboard — the landing), the counterparty
 * portal (`portal`), Login, the case frame, the palette and the dock. `scripts/screen-loaders-selftest.mjs` keeps this
 * table aligned with screens.ts and App.tsx's routes.
 *
 * DEPENDENCY-FREE (no runtime import; the selftest loads it under node, which never calls a loader).
 */

/** A page module: its default export is the screen's component. */
export type PageModule = { default: (props: any) => any };
export type PageLoader = () => Promise<PageModule>;

/** The screens that are part of the shell (entry chunk) and have no loader. */
export const SHELL_SCREENS: readonly string[] = ["home", "portal"];

export const SCREEN_LOADERS: Readonly<Record<string, PageLoader>> = {
  workspace: () => import("./pages/DealWorkspace"),
  dashboard: () => import("./pages/Dashboard"),
  copilot: () => import("./pages/Copilot"),
  counterparties: () => import("./pages/Counterparties"),
  groups: () => import("./pages/Groups"),
  cpt: () => import("./pages/Cpt"),
  sourcefeeds: () => import("./pages/SourceFeeds"),
  ipnotes: () => import("./pages/IpNotes"),
  deals: () => import("./pages/Deals"),
  structuring: () => import("./pages/Structuring"),
  spreading: () => import("./pages/Spreading"),
  docintel: () => import("./pages/DocIntel"),
  bankingasr: () => import("./pages/BankingAsr"),
  collateraljourney: () => import("./pages/CollateralJourney"),
  scf: () => import("./pages/Scf"),
  syndication: () => import("./pages/Syndication"),
  syndicationim: () => import("./pages/SyndicationIm"),
  risklab: () => import("./pages/RiskLab"),
  ratingquestionnaire: () => import("./pages/RatingQuestionnaire"),
  ratingmodifiers: () => import("./pages/RatingModifiers"),
  projections: () => import("./pages/Projections"),
  assessment: () => import("./pages/Assessment"),
  risknotes: () => import("./pages/RiskNotes"),
  pricinglab: () => import("./pages/PricingLab"),
  raroccase: () => import("./pages/RarocCase"),
  autodecisionquote: () => import("./pages/AutoDecisionQuote"),
  creditproposal: () => import("./pages/CreditProposal"),
  commentary: () => import("./pages/Commentary"),
  annexures: () => import("./pages/Annexures"),
  doccompare: () => import("./pages/DocCompare"),
  cockpit: () => import("./pages/DecisionCockpit"),
  committee: () => import("./pages/Committee"),
  committeemeetings: () => import("./pages/CommitteeMeetings"),
  coi: () => import("./pages/Coi"),
  notings: () => import("./pages/Notings"),
  cad: () => import("./pages/Cad"),
  docgen: () => import("./pages/DocGen"),
  docversions: () => import("./pages/DocVersions"),
  execution: () => import("./pages/Execution"),
  perfection: () => import("./pages/Perfection"),
  disbursement: () => import("./pages/Disbursement"),
  drawingpower: () => import("./pages/DrawingPower"),
  limits: () => import("./pages/Limits"),
  icrcountry: () => import("./pages/IcrCountryReview"),
  monitoring: () => import("./pages/Monitoring"),
  covenants: () => import("./pages/Covenants"),
  srm: () => import("./pages/Srm"),
  monitoringartifacts: () => import("./pages/MonitoringArtifacts"),
  escrow: () => import("./pages/Escrow"),
  exceptions: () => import("./pages/Exceptions"),
  customer360: () => import("./pages/Customer360"),
  exposures: () => import("./pages/Exposures"),
  globalcashflow: () => import("./pages/GlobalCashflow"),
  mis: () => import("./pages/Mis"),
  reportbuilder: () => import("./pages/ReportBuilder"),
  dashboarddesigner: () => import("./pages/DashboardDesigner"),
  portfoliodashboard: () => import("./pages/PortfolioDashboard"),
  ratingtransitions: () => import("./pages/RatingTransitions"),
  companyrating: () => import("./pages/CompanyRating"),
  rarocrollup: () => import("./pages/RarocRollup"),
  exports: () => import("./pages/Exports"),
  casework: () => import("./pages/Casework"),
  workflowtracker: () => import("./pages/WorkflowTracker"),
  tatreports: () => import("./pages/TatReports"),
  rulepacks: () => import("./pages/RulePacks"),
  calibrationpreview: () => import("./pages/CalibrationPreview"),
  masters: () => import("./pages/Masters"),
  memotemplates: () => import("./pages/MemoTemplates"),
  policylibrary: () => import("./pages/PolicyLibrary"),
  dataprotection: () => import("./pages/DataProtection"),
  accessreport: () => import("./pages/AccessReport"),
  useradmin: () => import("./pages/UserAdmin"),
  decisionmemory: () => import("./pages/DecisionMemory"),
  companyintel: () => import("./pages/CompanyIntel"),
  opportunities: () => import("./pages/Opportunities"),
  dataconnectors: () => import("./pages/DataConnectors"),
  thirdpartyreports: () => import("./pages/ThirdPartyReports"),
  borrowerprofilepolicy: () => import("./pages/BorrowerProfilePolicy"),
  modelbuilder: () => import("./pages/ModelBuilder"),
  formulabuilder: () => import("./pages/FormulaBuilder"),
  approvalrules: () => import("./pages/ApprovalRules"),
  governance: () => import("./pages/Governance"),
  llmconfig: () => import("./pages/LlmConfig"),
  llmusage: () => import("./pages/LlmUsage"),
  autodecisionmonitor: () => import("./pages/AutoDecisionMonitoring"),
  integrationhub: () => import("./pages/IntegrationHub"),
  channelintake: () => import("./pages/ChannelIntake"),
  apiusage: () => import("./pages/ApiUsage"),
  branding: () => import("./pages/Branding"),
  notifications: () => import("./pages/Notifications"),
  audit: () => import("./pages/AuditLog"),
};

const started = new Map<string, Promise<PageModule>>();

/**
 * The loader of `key`, memoised: the first call starts the chunk's fetch, every later call (React.lazy's first
 * render, a prefetch, the warm-up) gets the same promise. A failed fetch is forgotten, so the next ask retries.
 */
export function loadScreen(key: string): Promise<PageModule> | undefined {
  const load = SCREEN_LOADERS[key];
  if (!load) return undefined;
  let p = started.get(key);
  if (!p) {
    p = load();
    started.set(key, p);
    p.catch(() => { if (started.get(key) === p) started.delete(key); });
  }
  return p;
}

/** Whether `key`'s chunk was asked for already (prefetched, rendered or warmed). */
export const screenRequested = (key: string): boolean => started.has(key);

/* ---------------------------------------------------------------- idle prefetch */

type Idle = (cb: () => void) => void;
/** requestIdleCallback with a 2 s cap, else a short timeout (Safari has no requestIdleCallback). */
const defaultIdle: Idle = (cb) => {
  const w = (typeof window !== "undefined" ? window : undefined) as
    | { requestIdleCallback?: (f: () => void, o?: { timeout: number }) => number; setTimeout: (f: () => void, ms: number) => number }
    | undefined;
  if (!w) return;
  if (w.requestIdleCallback) w.requestIdleCallback(cb, { timeout: 2000 });
  else w.setTimeout(cb, 200);
};

/** Prefetching is off on the dev server (pages are unbundled there: thousands of module requests) and on Save-Data. */
function prefetchAllowed(): boolean {
  const env = (import.meta as unknown as { env?: { DEV?: boolean } }).env;
  if (env?.DEV) return false;
  const nav = (typeof navigator !== "undefined" ? navigator : undefined) as unknown as { connection?: { saveData?: boolean } } | undefined;
  return !nav?.connection?.saveData;
}

const queue: string[] = [];
let draining = false;
let idleImpl: Idle = defaultIdle;
const BATCH = 4;

function drain() {
  if (draining) return;
  draining = true;
  const next = () => {
    const batch: Promise<unknown>[] = [];
    while (batch.length < BATCH && queue.length > 0) {
      const key = queue.shift()!;
      if (screenRequested(key)) continue;
      const p = loadScreen(key);
      if (p) batch.push(p);
    }
    if (batch.length === 0 && queue.length === 0) { draining = false; return; }
    Promise.allSettled(batch).then(() => idleImpl(next));
  };
  idleImpl(next);
}

/**
 * Fetch these screens' chunks while the browser is idle, AHEAD of anything already queued (a workbench's sibling
 * tabs go before the general warm-up). Keys with no loader, or already requested, are skipped. Returns the keys
 * actually queued. Failures are ignored: the page still loads on first use.
 */
export function prefetchScreens(keys: readonly string[], opts: { front?: boolean } = {}): string[] {
  if (!prefetchAllowed()) return [];
  const wanted = [...new Set(keys)].filter((k) => SCREEN_LOADERS[k] && !screenRequested(k));
  // At the front, a key already waiting further back MOVES forward; at the back it stays where it is.
  const fresh = opts.front ? wanted : wanted.filter((k) => !queue.includes(k));
  if (fresh.length === 0) return [];
  if (opts.front) {
    for (const k of fresh) { const i = queue.indexOf(k); if (i >= 0) queue.splice(i, 1); }
    queue.unshift(...fresh);
  } else queue.push(...fresh);
  drain();
  return fresh;
}

/**
 * A workbench tab opened: warm its SIBLING tabs (the other tabs of that workbench the reader can open), so moving
 * along the tab strip never waits on a chunk. `tabs` comes from workbenches.ts `workbenchTabs(workbenchOf(view),
 * canOpen)`; the open tab itself is rendering already.
 */
export function prefetchSiblings(view: string, tabs: readonly string[]): string[] {
  return prefetchScreens(tabs.filter((k) => k !== view), { front: true });
}

let warmed = false;
/** Once per page load, after sign-in: every other page chunk, a few at a time while idle (after the siblings). */
export function warmAllScreens(): void {
  if (warmed) return;
  warmed = true;
  prefetchScreens(Object.keys(SCREEN_LOADERS));
}

/** Test hook: substitute the idle scheduler (the stack-free suite reads the queue order). */
export function __setIdleForTest(fn: Idle | null): void { idleImpl = fn ?? defaultIdle; }
export const __queueForTest = (): readonly string[] => queue.slice();
