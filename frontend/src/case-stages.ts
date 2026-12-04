/**
 * case-stages.ts — the case navigator's stage map (docs/CASE-NAV-PLAN.md §3; UI contract §12.1, §17).
 *
 * Every registry key (screens.ts) has exactly ONE journey place: one of the five case stages, the
 * deal worker's own work (`mywork`), the All-modules tree only (`modules`) or the shell (`shell`). The
 * five stage hubs (`stage-*`) map to their own stage. The stage order, the tab order inside each stage
 * (P = an inline tab, S = a tab under "More (n)") and the conditional tabs are declared here once; the
 * sidebar, the case frame, the hub's "In this stage" card, the lint rule `journey-place` and the case
 * selftest all read this file, so they cannot drift.
 *
 * DEPENDENCY-FREE BY CONSTRUCTION (contract §17 h): this module has no import statement at all, so the
 * node selftest (scripts/case-rules-selftest.mjs) and the lint can load it directly with node's type
 * stripping. Keep it that way: a runtime import here breaks both.
 *
 * Framing is a function of (navigation mode, view, active deal, counterparty) — never of this map
 * alone: a key's place says where it BELONGS, App.tsx decides whether it is framed.
 */

export type StageKey = "request" | "evidence" | "review" | "release" | "monitoring";
export type JourneyPlace = StageKey | "mywork" | "modules" | "shell";

/**
 * One tab of a stage. `primary` tabs render inline, the rest under "More (n)". `carry` says what the tab
 * link carries: the deal (NavLink to=key keeps ctx.ref) or the deal's counterparty as `cp`
 * (screens.ts dealModuleRoute). `appliesTo` marks a conditional tab, hidden ONLY on a stated flag.
 */
export type StageTab = {
  key: string;
  primary: boolean;
  carry: "deal" | "cp";
  appliesTo?: "syndicated" | "committee" | "coi";
  /** Deal Workspace: the case-wide tab that closes every stage's tab row. */
  caseWide?: boolean;
};

export type StageDef = { key: StageKey; n: number; label: string; hubKey: string; tabs: StageTab[] };

/** The registry group of the five hubs. screens.ts must use this exact string LITERAL (e2e_common's regex). */
export const CASE_GROUP = "Case";

/** Keys that belong to every stage (they keep the stage they were opened from). */
export const CASE_WIDE: ReadonlySet<string> = new Set(["workspace"]);

const P = (key: string, extra: Partial<StageTab> = {}): StageTab => ({ key, primary: true, carry: "deal", ...extra });
const Sx = (key: string, extra: Partial<StageTab> = {}): StageTab => ({ key, primary: false, carry: "deal", ...extra });
const WS: StageTab = { key: "workspace", primary: true, carry: "deal", caseWide: true };

export const STAGES: readonly StageDef[] = [
  {
    key: "request", n: 1, label: "Request & structure", hubKey: "stage-request",
    tabs: [
      P("counterparties", { carry: "cp" }), P("structuring"), P("collateraljourney", { carry: "cp" }),
      Sx("syndication", { appliesTo: "syndicated" }), Sx("syndicationim", { appliesTo: "syndicated" }),
      WS,
    ],
  },
  {
    key: "evidence", n: 2, label: "Evidence & appraisal", hubKey: "stage-evidence",
    tabs: [
      P("spreading"), P("docintel"), P("risklab"), P("pricinglab"),
      Sx("ratingquestionnaire"), Sx("ratingmodifiers"), Sx("projections"), Sx("assessment"), Sx("risknotes"), Sx("bankingasr"),
      Sx("sourcefeeds", { carry: "cp" }), Sx("thirdpartyreports"),
      WS,
    ],
  },
  {
    key: "review", n: 3, label: "Review & sanction", hubKey: "stage-review",
    tabs: [
      // The decision surface comes before the memo (plan §0.6).
      P("cockpit"), P("committee", { appliesTo: "committee" }), P("creditproposal"), P("commentary"),
      Sx("coi", { appliesTo: "coi" }), Sx("annexures"), Sx("doccompare"), Sx("notings"),
      WS,
    ],
  },
  {
    key: "release", n: 4, label: "Documentation & release", hubKey: "stage-release",
    tabs: [
      P("cad"), P("docgen"), P("limits", { carry: "cp" }), P("disbursement"),
      Sx("docversions"), Sx("execution"), Sx("perfection"), Sx("drawingpower"),
      WS,
    ],
  },
  {
    key: "monitoring", n: 5, label: "Monitoring", hubKey: "stage-monitoring",
    tabs: [
      P("covenants"), P("monitoring"), P("exceptions"), P("customer360"),
      Sx("srm"), Sx("monitoringartifacts"), Sx("escrow"),
      WS,
    ],
  },
];

export const STAGE_KEYS: readonly StageKey[] = STAGES.map((s) => s.key);

/**
 * The journey place of every registry key (76) and every hub (5). Binding (contract §12.1): a new
 * routed screen declares its place here, or lint `journey-place` fails.
 */
export const JOURNEY: Readonly<Record<string, JourneyPlace>> = {
  // ---- 1 Request & structure (workspace is case-wide; its home stage is the first)
  counterparties: "request", structuring: "request", collateraljourney: "request",
  syndication: "request", syndicationim: "request", workspace: "request",
  // ---- 2 Evidence & appraisal
  spreading: "evidence", docintel: "evidence", risklab: "evidence", pricinglab: "evidence",
  ratingquestionnaire: "evidence", ratingmodifiers: "evidence", projections: "evidence", assessment: "evidence",
  risknotes: "evidence",
  bankingasr: "evidence", sourcefeeds: "evidence", thirdpartyreports: "evidence",
  // ---- 3 Review & sanction
  cockpit: "review", committee: "review", creditproposal: "review", commentary: "review",
  coi: "review", annexures: "review", doccompare: "review", notings: "review",
  // ---- 4 Documentation & release
  cad: "release", docgen: "release", limits: "release", disbursement: "release",
  docversions: "release", execution: "release", perfection: "release", drawingpower: "release",
  // ---- 5 Monitoring
  covenants: "monitoring", monitoring: "monitoring", exceptions: "monitoring", customer360: "monitoring",
  srm: "monitoring", monitoringartifacts: "monitoring", escrow: "monitoring",
  // ---- the deal worker's own work (never framed)
  home: "mywork", deals: "mywork", casework: "mywork",
  // ---- All modules only (book, analytics, configuration, administration; never framed)
  dashboard: "modules", copilot: "modules", policylibrary: "modules", groups: "modules", cpt: "modules", ipnotes: "modules",
  decisionmemory: "modules", companyintel: "modules", opportunities: "modules",
  scf: "modules", raroccase: "modules", icrcountry: "modules", exposures: "modules", globalcashflow: "modules",
  mis: "modules", reportbuilder: "modules", ratingtransitions: "modules", companyrating: "modules",
  rarocrollup: "modules", exports: "modules", workflowtracker: "modules", tatreports: "modules",
  rulepacks: "modules", calibrationpreview: "modules", masters: "modules", memotemplates: "modules", borrowerprofilepolicy: "modules",
  modelbuilder: "modules", formulabuilder: "modules", approvalrules: "modules", governance: "modules",
  llmconfig: "modules", llmusage: "modules", integrationhub: "modules", dataconnectors: "modules", notifications: "modules", audit: "modules",
  dataprotection: "modules",
  // ---- the shell (external portal, NotFound: never framed)
  portal: "shell", notfound: "shell",
  // ---- the five stage hubs
  "stage-request": "request", "stage-evidence": "evidence", "stage-review": "review",
  "stage-release": "release", "stage-monitoring": "monitoring",
};

const HUBS: ReadonlySet<string> = new Set(STAGES.map((s) => s.hubKey));

/** The journey place of a key; undefined for a key the map does not know. */
export function journeyOf(key: string | null | undefined): JourneyPlace | undefined {
  return key ? JOURNEY[key] : undefined;
}

/** True for one of the five case stages (not mywork / modules / shell). */
export function isStageKey(place: string | null | undefined): place is StageKey {
  return place === "request" || place === "evidence" || place === "review" || place === "release" || place === "monitoring";
}

/** True for a stage hub key (`stage-*`). */
export function isHubKey(key: string | null | undefined): boolean {
  return !!key && HUBS.has(key);
}

/** The stage a key belongs to (a hub → its stage; a case-wide key → its home stage), or undefined. */
export function stageOf(key: string | null | undefined): StageKey | undefined {
  const p = journeyOf(key);
  return isStageKey(p) ? p : undefined;
}

export function stageDef(stage: StageKey): StageDef {
  return STAGES.find((s) => s.key === stage) ?? STAGES[0];
}

export function stageHubKey(stage: StageKey): string {
  return stageDef(stage).hubKey;
}

/** The stage label (nav label and hub title). */
export function stageLabel(stage: StageKey): string {
  return stageDef(stage).label;
}

/**
 * The flags conditional tabs read. Each is true / false only when a record STATES it; null means
 * unknown (no decision yet, a failed read, a legacy row) — and an unknown flag SHOWS the tab.
 */
export type StageTabFlags = { syndicated: boolean | null; committeeMode: boolean | null; coiRequired: boolean | null };
export const UNKNOWN_TAB_FLAGS: StageTabFlags = { syndicated: null, committeeMode: null, coiRequired: null };

/** True when the tab applies under these flags (hidden only on a stated flag). */
export function tabApplies(tab: StageTab, flags: StageTabFlags): boolean {
  switch (tab.appliesTo) {
    case "syndicated": return flags.syndicated !== false;
    // committee: hidden only when the decision states committeeMode === false.
    case "committee": return flags.committeeMode !== false;
    // coi: hidden only when the decision states BOTH requireCoiAttestation === false and committeeMode === false.
    case "coi": return !(flags.coiRequired === false && flags.committeeMode === false);
    default: return true;
  }
}

/** The stage's tabs in order, the conditional ones filtered per the stated flags (Deal Workspace last). */
export function stageTabs(stage: StageKey, flags: StageTabFlags = UNKNOWN_TAB_FLAGS): StageTab[] {
  return stageDef(stage).tabs.filter((t) => tabApplies(t, flags));
}

/** Every key the stages frame (39): the tabs of all five stages, Deal Workspace once. */
export function stageMappedKeys(): string[] {
  return Object.keys(JOURNEY).filter((k) => isStageKey(JOURNEY[k]) && !isHubKey(k));
}
