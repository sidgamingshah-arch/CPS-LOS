/**
 * workbenches.ts — the consolidated workbenches (docs/WORKBENCH-IA-PLAN.md §4, §5): sixteen workbenches in five
 * tiers, each a named set of the registry's screens shown as its tabs.
 *
 * A workbench adds no route of its own. Every tab is an existing screens.ts key, and that key stays the CANONICAL
 * route (`#/<screenKey>[/<ref>][?…]`): pages, links and tests keep their URLs. `#/wb-<key>[/<ref>]` is only an
 * alias, which the shell resolves (with `history.replaceState`) to the tab last used in that workbench when the
 * reader can still open it, else to its first tab the reader can open (`resolveWorkbench`). A tab keeps its
 * screen's own `scopeGroup`, so role scope is unchanged: a tab the reader cannot open is ABSENT, never disabled,
 * and a workbench with no openable tab is not listed at all.
 *
 * Every nav screen is in exactly one workbench, except Credit Intel (`copilot`: the CopilotDock is its home, and
 * the command palette still lists it); the shell routes (`portal`, `notfound`) are in none. The five stage hubs are
 * retired and are no registry keys (case-stages.ts RETIRED_HUBS keeps `stage-*` only for the redirect). The case
 * navigator's stages are made of the Deal Stages workbenches (case-stages.ts STAGES), which embed some Counterparty &
 * Group 360 tabs — an embed is never a second home. The lint rule `workbench-place` and the selftest
 * (scripts/workbench-selftest.mjs) enforce it.
 *
 * The workbench tab strip (workbench-tabs.tsx) renders in module navigation only, and only when the reader can open
 * two or more of the workbench's tabs; in case navigation a framed screen shows its stage's tabs instead.
 *
 * Two workbenches are SPLIT-PANE (wave W4, `split`): Evidence & Financials and CAM Authoring Studio name which tabs
 * sit on each side, and workbench-split.tsx shows the routed tab beside a tab of the other side on a wide screen. The
 * second pane's tab and the on / off switch are a per-browser preference (SPLIT_PREFS_KEY), never part of the URL.
 *
 * DEPENDENCY-FREE BY CONSTRUCTION, like case-stages.ts: this module has no import statement, so the node selftest
 * and the lint load it directly with node's type stripping. Callers pass the reader's `canOpen` (app-context
 * canOpen: the wholly-AI gate plus isNavItemInScope on the screen's scopeGroup) and, for labels, the registry.
 * Keep it that way: a runtime import here breaks both.
 */

export type WorkbenchTier = "Personal & Pipeline" | "Entity Hub" | "Deal Stages" | "Book & Research" | "Administration";

/** The tiers in navigation order. */
export const WORKBENCH_TIERS: readonly WorkbenchTier[] = [
  "Personal & Pipeline", "Entity Hub", "Deal Stages", "Book & Research", "Administration",
];

/** One tab: an existing screen key. `label` names the tab when it differs from the screen's registry label. */
export type WorkbenchTab = { key: string; label?: string };

/**
 * A split-pane workbench (docs/WORKBENCH-IA-PLAN.md wave W4): which of its tabs sit on each side when the reader
 * shows them side by side. Each side names tabs of THIS workbench (screen keys), the two sides never share one, and
 * a tab on neither side opens single-pane only. The routed tab renders on its own side; the other side shows a tab
 * the reader picked there (workbench-split.tsx). The selftest and the lint (workbench-place) check the shape.
 */
export type WorkbenchSplitConfig = { left: readonly string[]; right: readonly string[] };

export type Workbench = {
  key: string; label: string; tier: WorkbenchTier; tabs: readonly WorkbenchTab[];
  /** The rail's short name (the 80-px rail fits ~10 characters a line, two lines); the full `label` stays the
   *  name everywhere else (tooltip, screens panel, palette, strip). */
  rail?: string;
  /** Optional: the two panes of a split-pane workbench (source on the left, its figures / diff on the right). */
  split?: WorkbenchSplitConfig;
};

/** Every workbench key starts with this prefix; `#/wb-<key>` is the alias route. */
export const WORKBENCH_PREFIX = "wb-";

const T = (key: string, label?: string): WorkbenchTab => (label ? { key, label } : { key });

export const WORKBENCHES: readonly Workbench[] = [
  // ---- Personal & Pipeline
  { key: "wb-workspace", label: "My Workspace", rail: "My Workspace", tier: "Personal & Pipeline", tabs: [T("home"), T("casework")] },
  {
    key: "wb-pipeline", label: "Pipeline & RM Book", rail: "Pipeline", tier: "Personal & Pipeline",
    tabs: [
      T("deals"), T("opportunities"), T("cpt"), T("ipnotes"), T("scf"),
      // A pre-deal calculator: priced with no case (plan correction 4).
      T("raroccase", "Quick price"),
      // An indicative automated-decision quote, with no case (H.7).
      T("autodecisionquote", "Quick decision"),
      T("workspace", "Deal file"), T("workflowtracker", "Workflow & SLA"),
      T("committeemeetings"),
    ],
  },
  // ---- Entity Hub
  {
    key: "wb-counterparty", label: "Counterparty & Group 360", rail: "Client 360", tier: "Entity Hub",
    tabs: [
      T("counterparties"), T("customer360"), T("groups"), T("globalcashflow"), T("companyintel"), T("sourcefeeds"),
      // The country FI review sits beside the limit tree; its scope group stays Limits (plan correction 5).
      T("limits"), T("icrcountry"), T("collateraljourney"),
    ],
  },
  // ---- Deal Stages
  { key: "wb-request", label: "Request & Structuring", rail: "Request", tier: "Deal Stages", tabs: [T("structuring"), T("syndication"), T("syndicationim")] },
  {
    key: "wb-evidence", label: "Evidence & Financials", rail: "Evidence", tier: "Deal Stages",
    tabs: [T("docintel"), T("thirdpartyreports"), T("bankingasr"), T("spreading"), T("projections"), T("assessment")],
    // Source documents on the left, the figures read from them on the right.
    split: { left: ["docintel", "thirdpartyreports", "bankingasr"], right: ["spreading", "projections", "assessment"] },
  },
  {
    key: "wb-risk", label: "Risk, Rating & Pricing", rail: "Risk & Pricing", tier: "Deal Stages",
    tabs: [T("risklab"), T("ratingquestionnaire"), T("ratingmodifiers"), T("risknotes"), T("companyrating"), T("pricinglab")],
  },
  {
    key: "wb-cam", label: "CAM Authoring Studio", rail: "CAM Studio", tier: "Deal Stages",
    tabs: [T("creditproposal"), T("commentary"), T("annexures"), T("doccompare")],
    // The memo on the left, its version diff on the right.
    split: { left: ["creditproposal", "commentary", "annexures"], right: ["doccompare"] },
  },
  { key: "wb-decision", label: "Decision & Committee", rail: "Decision", tier: "Deal Stages", tabs: [T("cockpit"), T("committee"), T("coi"), T("notings")] },
  {
    key: "wb-release", label: "Docs, CAD & Release", rail: "Docs & Release", tier: "Deal Stages",
    tabs: [T("docgen"), T("docversions"), T("execution"), T("cad"), T("perfection"), T("disbursement"), T("drawingpower")],
  },
  {
    key: "wb-monitoring", label: "Covenants & Monitoring", rail: "Monitoring", tier: "Deal Stages",
    tabs: [T("covenants"), T("monitoring"), T("exceptions"), T("srm"), T("monitoringartifacts"), T("escrow")],
  },
  // ---- Book & Research
  {
    key: "wb-portfolio", label: "Portfolio Analytics & MIS", rail: "Portfolio", tier: "Book & Research",
    tabs: [T("dashboard"), T("exposures"), T("mis"), T("ratingtransitions"), T("rarocrollup"), T("tatreports"), T("reportbuilder"), T("exports"), T("portfoliodashboard"), T("dashboarddesigner")],
  },
  { key: "wb-knowledge", label: "Knowledge & Precedents", rail: "Knowledge", tier: "Book & Research", tabs: [T("policylibrary"), T("decisionmemory")] },
  // ---- Administration
  {
    key: "wb-policy", label: "Credit Policy & Rules Studio", rail: "Rules Studio", tier: "Administration",
    tabs: [
      T("rulepacks"), T("calibrationpreview"), T("modelbuilder"), T("formulabuilder"), T("approvalrules"), T("memotemplates"),
      T("borrowerprofilepolicy"), T("masters"), T("branding"),
    ],
  },
  { key: "wb-ai", label: "AI Governance & Telemetry", rail: "AI Controls", tier: "Administration", tabs: [T("governance"), T("llmconfig"), T("llmusage"), T("autodecisionmonitor")] },
  { key: "wb-integrations", label: "Integrations & Outbox", rail: "Interfaces", tier: "Administration", tabs: [T("integrationhub"), T("channelintake"), T("dataconnectors"), T("notifications"), T("apiusage")] },
  { key: "wb-audit", label: "Audit & Data Protection", rail: "Audit & Privacy", tier: "Administration", tabs: [T("audit"), T("dataprotection"), T("accessreport"), T("useradmin")] },
];

/**
 * Registry keys deliberately in no workbench: Credit Intel lives in the CopilotDock (its route still works and the
 * palette lists it); the portal and NotFound are shell routes. (The retired stage hubs are not registry keys at all.)
 */
export const OUTSIDE_WORKBENCHES: ReadonlySet<string> = new Set(["copilot", "portal", "notfound"]);

const BY_KEY: ReadonlyMap<string, Workbench> = new Map(WORKBENCHES.map((w) => [w.key, w]));
const BY_SCREEN: ReadonlyMap<string, Workbench> = (() => {
  const m = new Map<string, Workbench>();
  // First placement wins; a key placed twice is reported by the lint and the selftest, never resolved silently here.
  for (const w of WORKBENCHES) for (const t of w.tabs) if (!m.has(t.key)) m.set(t.key, w);
  return m;
})();

type CanOpen = (screenKey: string) => boolean;
const wbOf = (wb: Workbench | string | null | undefined): Workbench | undefined =>
  (typeof wb === "string" ? BY_KEY.get(wb) : wb ?? undefined);

/** True when the key names a workbench (`wb-…` alone is not enough: an unknown one is an unknown screen). */
export function isWorkbenchKey(key: string | null | undefined): boolean {
  return !!key && BY_KEY.has(key);
}

/** The workbench with this key, or undefined. */
export function workbenchMeta(key: string | null | undefined): Workbench | undefined {
  return key ? BY_KEY.get(key) : undefined;
}

/** The workbench a screen key is a tab of, or undefined (copilot, the shell routes, a retired `stage-*` hub, unknown keys). */
export function workbenchOf(screenKey: string | null | undefined): Workbench | undefined {
  return screenKey ? BY_SCREEN.get(screenKey) : undefined;
}

/** The workbench's tabs the reader can open, in order (a tab they cannot open is absent, never disabled). */
export function workbenchTabs(wb: Workbench | string, canOpen: CanOpen): WorkbenchTab[] {
  const w = wbOf(wb);
  return w ? w.tabs.filter((t) => canOpen(t.key)) : [];
}

/** The first tab the reader can open, or undefined when they can open none. */
export function defaultTab(wb: Workbench | string, canOpen: CanOpen): string | undefined {
  return workbenchTabs(wb, canOpen)[0]?.key;
}

/**
 * Where the workbench opens for this reader: the tab they last used there, when it is still one of its tabs and
 * they can open it; else its first tab they can open; undefined when they can open none.
 */
export function resolveWorkbench(wb: Workbench | string, canOpen: CanOpen, lastUsed?: string | null): string | undefined {
  const w = wbOf(wb);
  if (!w) return undefined;
  if (lastUsed && w.tabs.some((t) => t.key === lastUsed) && canOpen(lastUsed)) return lastUsed;
  return defaultTab(w, canOpen);
}

/**
 * The canonical screen an alias route `#/wb-<key>` resolves to: resolveWorkbench, or — when the reader can open
 * none of its tabs — the workbench's first tab, which the shell's scope guard then bounces exactly like any
 * out-of-scope deep link. Undefined for a key that is not a workbench (an unknown `wb-…` is an unknown screen).
 */
export function aliasTarget(key: string, canOpen: CanOpen, lastUsed?: string | null): string | undefined {
  const w = BY_KEY.get(key);
  if (!w) return undefined;
  return resolveWorkbench(w, canOpen, lastUsed) ?? w.tabs[0]?.key;
}

/** The alias hash of a workbench, carrying the active deal when there is one (`#/wb-<key>[/<ref>]`). */
export function aliasHash(key: string, ref?: string | null): string {
  return `#/${encodeURIComponent(key)}${ref ? `/${encodeURIComponent(ref)}` : ""}`;
}

/** The workbenches grouped by tier, in order; with `canOpen`, only those with at least one openable tab. */
export function workbenchesByTier(canOpen?: CanOpen): { tier: WorkbenchTier; items: Workbench[] }[] {
  return WORKBENCH_TIERS
    .map((tier) => ({ tier, items: WORKBENCHES.filter((w) => w.tier === tier && (!canOpen || w.tabs.some((t) => canOpen(t.key)))) }))
    .filter((g) => g.items.length > 0);
}

/**
 * Quick-access screens → their workbenches, deduplicated with the order kept; `via` is the first screen that named
 * the workbench (the rail draws that screen's icon). A screen in no workbench is dropped. The caller filters the
 * screens by canOpen first, so a shortcut never widens what the reader may open.
 */
export function workbenchShortcuts(screenKeys: readonly string[]): { wb: Workbench; via: string }[] {
  const out: { wb: Workbench; via: string }[] = [];
  for (const k of screenKeys) {
    const wb = BY_SCREEN.get(k);
    if (wb && !out.some((x) => x.wb.key === wb.key)) out.push({ wb, via: k });
  }
  return out;
}

/**
 * Where a quick-access workbench opens: the tab last used there when the reader can still open it, else the role's
 * own screen that named it (`via`, already filtered by canOpen) — a CAD desk's "Docs, CAD & Release" opens on the
 * CAD Checklist, not on the workbench's first tab.
 */
export function shortcutTarget(wb: Workbench | string, via: string, canOpen: CanOpen, lastUsed?: string | null): string {
  const w = wbOf(wb);
  if (w && lastUsed && w.tabs.some((t) => t.key === lastUsed) && canOpen(lastUsed)) return lastUsed;
  return via;
}

/* ---------------------------------------------------------------- the command palette over tabs */

/** A registry entry as the palette needs it (screens.ts ScreenMeta satisfies it). */
export type PaletteScreen = { key: string; label: string; group: string; nav: boolean };

export type PaletteKind = "case" | "workbench" | "screen" | "assistant";

/** One palette row: `terms` are what a query matches (the row label alone would hide a renamed tab's screen name). */
export type PaletteEntry = { kind: PaletteKind; key: string; label: string; section: string; meta: string; terms: string[] };

/** The palette's section titles, per kind. */
export const PALETTE_SECTIONS: Readonly<Record<PaletteKind, string>> = {
  case: "Case", workbench: "Workbenches", screen: "Screens", assistant: "Assistant",
};

/** The separator between a workbench and its tab in a palette label. */
export const TAB_SEPARATOR = " › ";

/**
 * The palette's navigation rows (pure): any nav screen in the registry group `caseGroup` under Case (none since the
 * stage hubs were retired, 2026-12-09); the workbenches themselves (their key opens the alias); every nav screen that
 * is a workbench tab as "<Workbench> › <Tab label>" (its key is the canonical route), matching its registry label
 * too; and any other nav screen — Credit Intel — under Assistant. `label` renders a name in the bank's nomenclature
 * (identity by default). Filtering by canOpen is the palette's job: a workbench row opens when any of its tabs does.
 */
export function paletteEntries(screens: readonly PaletteScreen[], opts: { caseGroup?: string; label?: (s: string) => string } = {}): PaletteEntry[] {
  const L = opts.label ?? ((s: string) => s);
  const caseGroup = opts.caseGroup ?? "Case";
  const nav = screens.filter((s) => s.nav);
  const byKey = new Map(nav.map((s) => [s.key, s]));
  const out: PaletteEntry[] = [];
  for (const s of nav) {
    if (s.group !== caseGroup) continue;
    out.push({ kind: "case", key: s.key, label: L(s.label), section: PALETTE_SECTIONS.case, meta: PALETTE_SECTIONS.case, terms: [L(s.label)] });
  }
  for (const w of WORKBENCHES) {
    out.push({ kind: "workbench", key: w.key, label: L(w.label), section: PALETTE_SECTIONS.workbench, meta: L(w.tier), terms: [L(w.label), L(w.tier)] });
  }
  for (const w of WORKBENCHES) {
    for (const t of w.tabs) {
      const s = byKey.get(t.key);
      if (!s) continue;
      const screenLabel = L(s.label);
      const tabLabel = t.label ? L(t.label) : screenLabel;
      out.push({
        kind: "screen", key: s.key, label: `${L(w.label)}${TAB_SEPARATOR}${tabLabel}`, section: PALETTE_SECTIONS.screen,
        meta: tabLabel !== screenLabel ? screenLabel : L(w.tier), terms: [tabLabel, screenLabel, L(w.label)],
      });
    }
  }
  for (const s of nav) {
    if (s.group === caseGroup || BY_SCREEN.has(s.key)) continue;
    out.push({ kind: "assistant", key: s.key, label: L(s.label), section: PALETTE_SECTIONS.assistant, meta: PALETTE_SECTIONS.assistant, terms: [L(s.label)] });
  }
  return out;
}

/* ---------------------------------------------------------------- the last tab used in each workbench */

/**
 * sessionStorage key of {workbenchKey: screenKey}. A session key (session.ts SESSION_KEYS): it records where the
 * signed-in person worked in THIS tab, so it goes at this tab's logout with the rest of its working set, and another
 * tab's is never touched (SEC-05). Every read and write is best-effort and never throws (a blocked store, a non-browser
 * runtime).
 */
export const LAST_TAB_KEY = "helix.wb.lastTab";

export function loadLastTabs(): Record<string, string> {
  try {
    const v = JSON.parse(sessionStorage.getItem(LAST_TAB_KEY) ?? "{}");
    if (!v || typeof v !== "object" || Array.isArray(v)) return {};
    return Object.fromEntries(Object.entries(v).filter(([w, k]) => BY_KEY.has(w) && typeof k === "string")) as Record<string, string>;
  } catch { return {}; }
}

/** The tab last used in a workbench, or undefined. */
export function lastTab(key: string): string | undefined {
  return loadLastTabs()[key];
}

/** Record a screen as its workbench's last-used tab (a screen in no workbench is ignored). */
export function rememberTab(screenKey: string): void {
  const wb = BY_SCREEN.get(screenKey);
  if (!wb) return;
  try {
    const cur = loadLastTabs();
    if (cur[wb.key] === screenKey) return;
    sessionStorage.setItem(LAST_TAB_KEY, JSON.stringify({ ...cur, [wb.key]: screenKey }));
  } catch { /* best-effort */ }
}

/* ---------------------------------------------------------------- split-pane workbenches (wave W4) */

/** The two sides of a split-pane workbench. */
export type PaneSide = "left" | "right";

/** The viewport width (px) from which a split-pane workbench offers "Side by side"; below it the view is single-pane. */
export const SPLIT_MIN_VIEWPORT = 1280;
/** The narrowest a pane may be (px): side by side needs room for two of them and the gap between. */
export const SPLIT_MIN_PANE = 520;
/** The gap between the two panes (px; styles.css `.wb-split[data-split="on"] .wb-panes`). */
export const SPLIT_GAP = 16;

/** True when a page area this wide (px) holds two panes of SPLIT_MIN_PANE and the gap between them. */
export function splitFits(width: number | null | undefined): boolean {
  return typeof width === "number" && Number.isFinite(width) && width >= 2 * SPLIT_MIN_PANE + SPLIT_GAP;
}

/** The other side. */
export function otherSide(side: PaneSide): PaneSide {
  return side === "left" ? "right" : "left";
}

/**
 * The split-pane workbench a screen key belongs to and its side, or undefined: a screen in no workbench, in one
 * without a split, or on neither side of its workbench's split.
 */
export function splitOf(screenKey: string | null | undefined): { wb: Workbench; side: PaneSide } | undefined {
  if (!screenKey) return undefined;
  const wb = BY_SCREEN.get(screenKey);
  if (!wb?.split) return undefined;
  if (wb.split.left.includes(screenKey)) return { wb, side: "left" };
  if (wb.split.right.includes(screenKey)) return { wb, side: "right" };
  return undefined;
}

/**
 * One side's tabs the reader can open, in the side's order. A key the side names that is not a tab of the workbench
 * is dropped (the selftest and the lint fail on it), so a side never reaches a screen outside its workbench.
 */
export function splitSideTabs(wb: Workbench | string, side: PaneSide, canOpen: CanOpen): WorkbenchTab[] {
  const w = wbOf(wb);
  if (!w?.split) return [];
  const out: WorkbenchTab[] = [];
  for (const k of w.split[side]) {
    const tab = w.tabs.find((t) => t.key === k);
    if (tab && canOpen(k)) out.push(tab);
  }
  return out;
}

/**
 * The tab the SECOND pane shows beside the routed screen `primary`: the tab remembered on the other side when it is
 * still one of that side's tabs and the reader can open it, else that side's first tab they can open; undefined when
 * `primary` is on no split side or the reader can open nothing on the other side (no side by side for them).
 */
export function splitSecondary(primary: string, canOpen: CanOpen, remembered?: string | null): string | undefined {
  const at = splitOf(primary);
  if (!at) return undefined;
  const tabs = splitSideTabs(at.wb, otherSide(at.side), canOpen);
  if (remembered && tabs.some((t) => t.key === remembered)) return remembered;
  return tabs[0]?.key;
}

/** One workbench's split preference: side by side on or off (off by default), and the tab last shown on each side. */
export type SplitPref = { on: boolean; left?: string; right?: string };

/**
 * localStorage key of {workbenchKey: SplitPref}. A per-browser layout preference (like the pinned screens panel), not
 * a session key: the second pane's tab lives here ONLY — the URL is always the routed tab's canonical route. Every
 * read and write is best-effort and never throws (a blocked store, a non-browser runtime).
 */
export const SPLIT_PREFS_KEY = "helix.wb.split";

/** Every split workbench's stored preference (junk, an unknown or unsplit workbench, a tab on no side are dropped). */
export function loadSplitPrefs(): Record<string, SplitPref> {
  try {
    const v: unknown = JSON.parse(localStorage.getItem(SPLIT_PREFS_KEY) ?? "{}");
    if (!v || typeof v !== "object" || Array.isArray(v)) return {};
    const out: Record<string, SplitPref> = {};
    for (const [k, raw] of Object.entries(v as Record<string, unknown>)) {
      const split = BY_KEY.get(k)?.split;
      if (!split || !raw || typeof raw !== "object" || Array.isArray(raw)) continue;
      const r = raw as Record<string, unknown>;
      const pref: SplitPref = { on: r.on === true };
      for (const side of ["left", "right"] as const) {
        const t = r[side];
        if (typeof t === "string" && split[side].includes(t)) pref[side] = t;
      }
      out[k] = pref;
    }
    return out;
  } catch { return {}; }
}

/** Store the preferences (best-effort: a blocked store keeps them for this page's life only). */
export function saveSplitPrefs(prefs: Record<string, SplitPref>): void {
  try { localStorage.setItem(SPLIT_PREFS_KEY, JSON.stringify(prefs)); } catch { /* best-effort */ }
}

/** The preferences with side by side turned on or off for a split workbench (pure; any other key: unchanged). */
export function withSplitOn(prefs: Record<string, SplitPref>, key: string, on: boolean): Record<string, SplitPref> {
  if (!BY_KEY.get(key)?.split) return prefs;
  const cur = prefs[key] ?? { on: false };
  return cur.on === on ? prefs : { ...prefs, [key]: { ...cur, on } };
}

/** The preferences with `screenKey` remembered on one side of a split workbench (pure; a key not on that side: unchanged). */
export function withPaneTab(prefs: Record<string, SplitPref>, key: string, side: PaneSide, screenKey: string): Record<string, SplitPref> {
  if (!BY_KEY.get(key)?.split?.[side].includes(screenKey)) return prefs;
  const cur = prefs[key] ?? { on: false };
  return cur[side] === screenKey ? prefs : { ...prefs, [key]: { ...cur, [side]: screenKey } };
}
