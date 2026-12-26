/**
 * case-stages.ts — the case navigator's stage map (docs/CASE-NAV-PLAN.md §3; docs/WORKBENCH-IA-PLAN.md §3, §4;
 * UI contract §12.1, §17).
 *
 * STAGES ARE MADE OF WORKBENCHES. Each of the five case stages declares, in order, the workbench(es) of the
 * "Deal Stages" tier it shows (workbenches.ts), each as one GROUP of tabs: the workbench's own tabs, in the
 * workbench's order, then the stage's EMBEDS for that group. An embed is a tab whose HOME workbench is elsewhere
 * (Counterparty & Group 360) but which this stage shows under its own label — the borrower and the collateral at
 * Request, the source feeds at Evidence, the limit tree at Release, Customer-360 at Monitoring (plan corrections 1
 * and 2). An embed is never a second home: the module tree, the palette and the workbench strip know only its home.
 * Each stage also names a `landing`: the tab the case opens on in that stage (ctx.openCase, the stepper, the rail
 * chip, the screens panel and a retired `#/stage-<x>` link).
 *
 * Every registry key (screens.ts) has exactly ONE journey place: one of the five case stages, the deal worker's own
 * work (`mywork`), the All-screens tree only (`modules`) or the shell (`shell`). The CASE-WIDE keys (the Deal file,
 * Workflow & SLA and Notings) belong to every stage: they are links in the case band, never stage tabs (Notings is
 * also a tab of Decision & Committee), and they keep the stage they were opened from. The tab order, the primary /
 * secondary split (P = an inline tab, S = a tab under the group's "More (n)") and the conditional tabs are declared
 * here once; the case frame, the stage summary strip, the lint rules `journey-place` / `workbench-place` and both
 * selftests read this file, so they cannot drift. The lint checks each group against workbenches.ts: a stage's tabs
 * are exactly its workbenches' tabs plus its embeds.
 *
 * The five stage hubs (`#/stage-<x>`) are RETIRED (owner decision 2026-12-09): their status and readiness live in
 * the case frame's stage summary strip. RETIRED_HUBS keeps their keys only so an old link or bookmark redirects
 * (history.replaceState) to that stage's landing; no hub is a registry key.
 *
 * DEPENDENCY-FREE BY CONSTRUCTION (contract §17 h): this module has no import statement at all, so the
 * node selftests and the lint can load it directly with node's type stripping. Keep it that way: a runtime
 * import here breaks them.
 *
 * Framing is a function of (navigation mode, view, active deal, counterparty) — never of this map
 * alone: a key's place says where it BELONGS, App.tsx decides whether it is framed.
 */

export type StageKey = "request" | "evidence" | "review" | "release" | "monitoring";
export type JourneyPlace = StageKey | "mywork" | "modules" | "shell";

/**
 * One tab of a stage. `primary` tabs render inline, the rest under their group's "More (n)". `carry` says what the
 * tab link carries: the deal (NavLink to=key keeps ctx.ref) or the deal's counterparty as `cp` (screens.ts
 * dealModuleRoute). `appliesTo` marks a conditional tab, hidden ONLY on a stated flag.
 */
export type StageTab = {
  key: string;
  primary: boolean;
  carry: "deal" | "cp";
  appliesTo?: "syndicated" | "committee" | "coi";
  /** The workbench whose group shows the tab on this stage: its home workbench, or — for an embed — the group it closes. */
  workbench: string;
  /** An embed: the tab's home workbench is another one (never a second home); the stage shows it at the end of its group. */
  embed?: boolean;
  /** The tab's own label on this stage, before nomenclature (embeds only: "Borrower", "Limits tree"). */
  label?: string;
};

/** One workbench of a stage, as its tab group: the workbench's tabs in its own order, then this stage's embeds. */
export type StageGroup = { workbench: string; tabs: readonly StageTab[] };

export type StageDef = {
  key: StageKey; n: number; label: string;
  /** The tab the case opens on in this stage (stageEntry falls back to the first tab the reader can open). */
  landing: string;
  /** The stage's workbenches, in order, each with its embeds. */
  groups: readonly StageGroup[];
  /** Every tab of the stage, group by group (derived from `groups`). */
  tabs: readonly StageTab[];
};

/** A case-wide key: a link in the case band on every stage, with the label it carries there. */
export type CaseWideLink = { key: string; label: string };

/**
 * The case-wide screens (plan correction 6): the deal file, the workflow tracker (its owner-only Withdraw case is the
 * page's own GateButton) and the notings register. Links in the case band, never stage tabs.
 */
export const CASE_WIDE_LINKS: readonly CaseWideLink[] = [
  { key: "workspace", label: "Deal file" },
  { key: "workflowtracker", label: "Workflow & SLA" },
  { key: "notings", label: "Notings" },
];

/** Keys that belong to every stage (they keep the stage they were opened from). */
export const CASE_WIDE: ReadonlySet<string> = new Set(CASE_WIDE_LINKS.map((l) => l.key));

type TabSpec = Omit<StageTab, "workbench">;
const P = (key: string, extra: Partial<TabSpec> = {}): TabSpec => ({ key, primary: true, carry: "deal", ...extra });
const Sx = (key: string, extra: Partial<TabSpec> = {}): TabSpec => ({ key, primary: false, carry: "deal", ...extra });
/** An embed: a tab of another workbench, shown on this stage under `label`. */
const E = (tab: TabSpec, label: string): TabSpec => ({ ...tab, embed: true, label });
const group = (workbench: string, tabs: TabSpec[], embeds: TabSpec[] = []): StageGroup =>
  ({ workbench, tabs: [...tabs, ...embeds].map((t) => ({ ...t, workbench })) });
const stage = (key: StageKey, n: number, label: string, landing: string, groups: StageGroup[]): StageDef =>
  ({ key, n, label, landing, groups, tabs: groups.flatMap((g) => g.tabs) });

export const STAGES: readonly StageDef[] = [
  stage("request", 1, "Request & structure", "structuring", [
    group("wb-request",
      [P("structuring"), Sx("syndication", { appliesTo: "syndicated" }), Sx("syndicationim", { appliesTo: "syndicated" })],
      // The borrower and its collateral stay in stage 1 (KYC / CDD is a stage-1 act; plan correction 1).
      [E(P("counterparties", { carry: "cp" }), "Borrower"), E(P("collateraljourney", { carry: "cp" }), "Collateral")]),
  ]),
  stage("evidence", 2, "Evidence & appraisal", "docintel", [
    group("wb-evidence",
      [P("docintel"), Sx("thirdpartyreports"), Sx("bankingasr"), P("spreading"), Sx("projections"), Sx("assessment")],
      [E(Sx("sourcefeeds", { carry: "cp" }), "Source feeds")]),
    group("wb-risk",
      [P("risklab"), Sx("ratingquestionnaire"), Sx("ratingmodifiers"), Sx("risknotes"), Sx("companyrating"), P("pricinglab")]),
  ]),
  stage("review", 3, "Review & sanction", "cockpit", [
    // The memo first in the row; the case opens on the decision surface (the landing, plan §0.6).
    group("wb-cam", [P("creditproposal"), P("commentary"), Sx("annexures"), Sx("doccompare")]),
    group("wb-decision", [P("cockpit"), P("committee", { appliesTo: "committee" }), Sx("coi", { appliesTo: "coi" }), Sx("notings")]),
  ]),
  stage("release", 4, "Documentation & release", "cad", [
    group("wb-release",
      [P("docgen"), Sx("docversions"), Sx("execution"), P("cad"), Sx("perfection"), P("disbursement"), Sx("drawingpower")],
      // The limit tree is read at release (plan correction 2).
      [E(P("limits", { carry: "cp" }), "Limits tree")]),
  ]),
  stage("monitoring", 5, "Monitoring", "covenants", [
    group("wb-monitoring",
      [P("covenants"), P("monitoring"), P("exceptions"), Sx("srm"), Sx("monitoringartifacts"), Sx("escrow")],
      [E(P("customer360"), "Customer-360")]),
  ]),
];

export const STAGE_KEYS: readonly StageKey[] = STAGES.map((s) => s.key);

/**
 * The journey place of every registry key (84). Binding (contract §12.1): a new routed screen declares its
 * place here, or lint `journey-place` fails. A stage-placed key is a tab of that stage (a workbench tab or an
 * embed) or case-wide.
 */
export const JOURNEY: Readonly<Record<string, JourneyPlace>> = {
  // ---- 1 Request & structure (the case-wide Deal file and Workflow & SLA keep their home stage, the first)
  structuring: "request", syndication: "request", syndicationim: "request",
  counterparties: "request", collateraljourney: "request",
  workspace: "request", workflowtracker: "request",
  // ---- 2 Evidence & appraisal (Evidence & Financials, then Risk, Rating & Pricing)
  docintel: "evidence", thirdpartyreports: "evidence", bankingasr: "evidence", spreading: "evidence",
  projections: "evidence", assessment: "evidence", sourcefeeds: "evidence",
  risklab: "evidence", ratingquestionnaire: "evidence", ratingmodifiers: "evidence", risknotes: "evidence",
  companyrating: "evidence", pricinglab: "evidence",
  // ---- 3 Review & sanction (CAM Authoring Studio, then Decision & Committee; Notings is case-wide too)
  creditproposal: "review", commentary: "review", annexures: "review", doccompare: "review",
  cockpit: "review", committee: "review", coi: "review", notings: "review",
  // ---- 4 Documentation & release
  docgen: "release", docversions: "release", execution: "release", cad: "release", perfection: "release",
  disbursement: "release", drawingpower: "release", limits: "release",
  // ---- 5 Monitoring
  covenants: "monitoring", monitoring: "monitoring", exceptions: "monitoring", srm: "monitoring",
  monitoringartifacts: "monitoring", escrow: "monitoring", customer360: "monitoring",
  // ---- the deal worker's own work (never framed)
  home: "mywork", deals: "mywork", casework: "mywork",
  // ---- All screens only (book, analytics, configuration, administration; never framed)
  dashboard: "modules", copilot: "modules", policylibrary: "modules", groups: "modules", cpt: "modules", ipnotes: "modules",
  decisionmemory: "modules", companyintel: "modules", opportunities: "modules",
  // raroccase: a pre-deal calculator (Pipeline & RM Book → Quick price, plan correction 4): it needs no case.
  scf: "modules", raroccase: "modules", icrcountry: "modules", exposures: "modules", globalcashflow: "modules",
  autodecisionquote: "modules",
  committeemeetings: "modules",
  mis: "modules", reportbuilder: "modules", ratingtransitions: "modules",
  rarocrollup: "modules", exports: "modules", tatreports: "modules", portfoliodashboard: "modules",
  dashboarddesigner: "modules",
  rulepacks: "modules", calibrationpreview: "modules", masters: "modules", memotemplates: "modules", borrowerprofilepolicy: "modules",
  modelbuilder: "modules", formulabuilder: "modules", approvalrules: "modules", governance: "modules",
  llmconfig: "modules", llmusage: "modules", integrationhub: "modules", channelintake: "modules", apiusage: "modules", branding: "modules", dataconnectors: "modules", notifications: "modules", audit: "modules",
  dataprotection: "modules", autodecisionmonitor: "modules",
  accessreport: "modules",
  useradmin: "modules",
  // ---- the shell (external portal, NotFound: never framed)
  portal: "shell", notfound: "shell",
};

/**
 * The five retired stage hubs → their stage. Kept ONLY so `#/stage-<x>[/<ref>]` (a bookmark, an old link, a stored
 * caseLanding) redirects to that stage's landing; never a registry key, a tab or a link target.
 */
export const RETIRED_HUBS: Readonly<Record<string, StageKey>> = {
  "stage-request": "request", "stage-evidence": "evidence", "stage-review": "review",
  "stage-release": "release", "stage-monitoring": "monitoring",
};

/** The journey place of a key; undefined for a key the map does not know. */
export function journeyOf(key: string | null | undefined): JourneyPlace | undefined {
  return key ? JOURNEY[key] : undefined;
}

/** True for one of the five case stages (not mywork / modules / shell). */
export function isStageKey(place: string | null | undefined): place is StageKey {
  return place === "request" || place === "evidence" || place === "review" || place === "release" || place === "monitoring";
}

/** True for a retired stage hub key (`stage-*`) — only the redirect asks. */
export function isHubKey(key: string | null | undefined): boolean {
  return !!key && Object.prototype.hasOwnProperty.call(RETIRED_HUBS, key);
}

/** The stage a key belongs to (a case-wide key → its home stage), or undefined. */
export function stageOf(key: string | null | undefined): StageKey | undefined {
  const p = journeyOf(key);
  return isStageKey(p) ? p : undefined;
}

export function stageDef(stage: StageKey): StageDef {
  return STAGES.find((s) => s.key === stage) ?? STAGES[0];
}

/** The stage label (the stepper's and the strip's). */
export function stageLabel(stage: StageKey): string {
  return stageDef(stage).label;
}

/** The tab a stage opens on (before the reader's scope: see stageEntry). */
export function stageLanding(stage: StageKey): string {
  return stageDef(stage).landing;
}

/**
 * The flags conditional tabs read. Each is true / false only when a record STATES it; null means
 * unknown (no decision yet, a failed read, a legacy row) — and an unknown flag SHOWS the tab.
 */
export type StageTabFlags = { syndicated: boolean | null; committeeMode: boolean | null; coiRequired: boolean | null };
export const UNKNOWN_TAB_FLAGS: StageTabFlags = { syndicated: null, committeeMode: null, coiRequired: null };

/** True when the tab applies under these flags (hidden only on a stated flag). */
export function tabApplies(tab: Pick<StageTab, "appliesTo">, flags: StageTabFlags): boolean {
  switch (tab.appliesTo) {
    case "syndicated": return flags.syndicated !== false;
    // committee: hidden only when the decision states committeeMode === false.
    case "committee": return flags.committeeMode !== false;
    // coi: hidden only when the decision states BOTH requireCoiAttestation === false and committeeMode === false.
    case "coi": return !(flags.coiRequired === false && flags.committeeMode === false);
    default: return true;
  }
}

/** The stage's tabs in order, group by group, the conditional ones filtered per the stated flags. */
export function stageTabs(stage: StageKey, flags: StageTabFlags = UNKNOWN_TAB_FLAGS): StageTab[] {
  return stageDef(stage).tabs.filter((t) => tabApplies(t, flags));
}

/** The stage's tab groups (one per workbench), each filtered per the flags and, with `canOpen`, by the reader's scope. */
export function stageGroups(stage: StageKey, flags: StageTabFlags = UNKNOWN_TAB_FLAGS, canOpen?: (key: string) => boolean): StageGroup[] {
  return stageDef(stage).groups
    .map((g) => ({ workbench: g.workbench, tabs: g.tabs.filter((t) => tabApplies(t, flags) && (!canOpen || canOpen(t.key))) }))
    .filter((g) => g.tabs.length > 0);
}

/** The stage a tab of the stage rows belongs to (a workbench tab or an embed), or undefined (case-wide, unframed keys). */
export function stageOfTab(key: string | null | undefined): StageKey | undefined {
  if (!key) return undefined;
  return STAGES.find((s) => s.tabs.some((t) => t.key === key))?.key;
}

/**
 * Where a stage opens for this reader: its landing when they can open it, else the first of its tabs they can open
 * (group order), else undefined — a stage whose screens are all outside the reader's scope opens nowhere (its status
 * is still on the stepper). A conditional tab is a candidate only while it applies.
 */
export function stageEntry(stage: StageKey, canOpen: (key: string) => boolean, flags: StageTabFlags = UNKNOWN_TAB_FLAGS): string | undefined {
  const def = stageDef(stage);
  const landing = def.tabs.find((t) => t.key === def.landing);
  if (landing && tabApplies(landing, flags) && canOpen(landing.key)) return landing.key;
  return def.tabs.find((t) => tabApplies(t, flags) && canOpen(t.key))?.key;
}

/**
 * The canonical screen a retired hub route `#/stage-<x>` redirects to: stageEntry for this reader, or — when they can
 * open none of the stage's tabs — its landing, which the shell's scope guard then bounces like any out-of-scope deep
 * link. Undefined for a key that is not a retired hub.
 */
export function hubRedirect(key: string | null | undefined, canOpen: (key: string) => boolean): string | undefined {
  if (!key || !isHubKey(key)) return undefined;
  const stage = RETIRED_HUBS[key];
  return stageEntry(stage, canOpen) ?? stageLanding(stage);
}

/** Every key the stages frame (43): the keys placed in a stage — every stage tab and embed, and the case-wide keys. */
export function stageMappedKeys(): string[] {
  return Object.keys(JOURNEY).filter((k) => isStageKey(JOURNEY[k]));
}
