import { createContext, useContext } from "react";
import { screenMeta, writesDealToUrl } from "./screens";
import { isNavItemInScope, type NavMode, type Workspace } from "./role-scope";

/**
 * Navigation options. Each has its OWN channel (docs/UI-CONTRACT.md §2.5–2.6):
 *  - filter  a book filter, `all` or `<dim>:<value>` (Exposures dims stage|segment|grade|
 *            jurisdiction|status|name|counterparty; Deals accepts counterparty:<ref>).
 *            A filter NEVER touches the active deal.
 *  - focus   `<kind>:<id>` consumed once by useFocus(kind) to preselect a record / tab / section.
 *  - cp      a counterparty reference for counterparty-scoped screens.
 *  - replace REPLACE the current history entry instead of pushing one (a redirect the user did not ask
 *            for — e.g. opening a case and then moving to its active stage — must not become a Back target).
 */
export type NavOpts = { filter?: string; focus?: string; cp?: string; replace?: boolean };

/**
 * nav(view, ref?, opts?). `ref` undefined keeps the active deal; a string sets it; "" clears it.
 * A ref shaped like a filter (`all` or `<word>:<x>`) is rerouted to opts.filter with a console
 * warning — the permanent guard against the Dashboard/MIS filter-in-ref defect.
 */
export type Nav = (view: string, ref?: string, opts?: NavOpts) => void;

/**
 * true / "err" = error toast; "ok" / omitted = success. The three refusal kinds stay 7 s and name
 * the rule that refused (contract §7.5): "sod" = segregation of duties (HumanBadge prefix),
 * "authority" = role / authority / posture (neutral NOT AUTHORISED), "capability" = an AI capability
 * switched off (neutral AI CAPABILITY OFF). useAction classifies a 403 with classifyRefusal().
 */
export type NotifyKind = boolean | "err" | "sod" | "authority" | "capability" | "ok";

export interface AppCtx {
  actor: string;
  /**
   * The acting identity's roles, resolved from the ACTOR_ROLE master at login
   * (echoed by /config/api/auth/login). Drives role-scoped navigation + the
   * role-scoped landing dashboards. Empty array = no roles known → treated as
   * default-permissive (see role-scope.ts). The server-side RBAC gate remains
   * the source of truth; this only shapes the UI.
   */
  roles: string[];
  notify: (text: string, kind?: NotifyKind) => void;
  nav: Nav;
  /**
   * The single active deal (contract §2.1). Pages read it through useDeal() / <RequireDeal> and
   * change it only through setDeal(). Local state seeded from it is forbidden (lint
   * no-local-ref-state). Undefined when no deal is active.
   */
  ref?: string;
  /**
   * Resolved enabled-state of every governed AI capability, keyed by capability key
   * (e.g. "doc-intel", "rag-overlay"). Empty map = treat all as enabled (conservative fallback).
   * Read it through useAiCapability(key).
   */
  aiEnabled: Record<string, boolean>;

  /* ---- foundation additions (all optional-safe for the default context) ---- */
  /** The current view key (screens.ts). */
  view: string;
  /** Book filter (useFilter()). */
  filter?: string;
  /** Pending focus `<kind>:<id>` (useFocus(kind) consumes it). */
  focus?: string;
  /** Increments on every nav that sets a focus, so the same focus twice still re-fires. */
  focusSeq: number;
  /** Explicit counterparty reference; useCounterparty() falls back to the active deal's. */
  cp?: string;
  /** Change the active deal, keeping the view (replace-state in the URL; recorded in recent deals). */
  setDeal: (ref?: string) => void;
  /** Change the active counterparty, keeping the view. */
  setCounterparty: (cp?: string) => void;
  /** Change (or clear) the filter, keeping the view and the deal. */
  setFilter: (filter?: string) => void;
  /** Clear the pending focus once a page has applied it. */
  consumeFocus: () => void;
  /**
   * Re-fetch the whole AI posture — governance.resolved() (the capability switches) AND the LLM
   * provider — so nav, AI controls and every AI lane chip follow an approved toggle at once.
   */
  refreshAi: () => Promise<void>;
  /**
   * Re-read only the LLM provider. LLM Configuration calls it after a save (llm.saveConfig also
   * fires LLM_CHANGED_EVENT, which the shell answers the same way); the shell also re-reads on
   * window focus. Optional so the portal shell's context needs none.
   */
  refreshLlm?: () => Promise<void>;
  /**
   * The configured LLM provider from the governed chokepoint: "none" on the shipped default
   * (no model is ever called), a provider name when live, null when it could not be read,
   * undefined while loading. The PageHeader AI lane follows it (critic correction 20). It is
   * refreshed by refreshAi / refreshLlm, on LLM_CHANGED_EVENT and on window focus — never stale
   * for a session.
   */
  llmProvider?: string | null;
  /** Most-recent-first deal references (max 8). */
  recentDeals: string[];
  /** The resolved role workspace (role-scope.ts), for canOpen. */
  workspace?: Workspace;
  /** DealContextBar registers while mounted; the topbar hides its deal chip only then. */
  registerDealBar: () => () => void;
  dealBarMounted: boolean;

  /* ---- case navigator (contract §2.7, §16) ---- */
  /**
   * The navigation mode: "case" (the case frame and its stages) or "modules" (the workbench tree). A per-actor
   * preference (helix.nav.mode), resolved by role-scope resolveNavMode; never part of the URL.
   * Optional so the portal shell's context needs none; absent reads "modules".
   */
  navMode?: NavMode;
  /** Where the mode came from: the actor's explicit choice, the role's ROLE_WORKSPACE navMode, or the lane default. */
  navModeSource?: "explicit" | "role" | "default";
  /**
   * Open a deal as a CASE (docs/NAV-REDESIGN.md §2.3; docs/WORKBENCH-IA-PLAN.md §5): in case navigation at its
   * ACTIVE stage's landing, or the tab of that stage its next action targets — read from the case state once it
   * has loaded, the jump replacing the history entry — and in module navigation in its Deal Workspace. Optional:
   * a consumer without it falls back to nav("workspace", ref).
   */
  openCase?: (ref: string) => void;
  /** Store the actor's explicit choice. */
  setNavMode?: (mode: NavMode) => void;
  /** Drop the actor's explicit choice (back to the role default). */
  resetNavMode?: () => void;
}

export const AppContext = createContext<AppCtx>({
  // No default identity: a missing actor is NO actor (never a fabricated "demo.user").
  // After a real login the provider supplies the logged-in username.
  actor: "",
  roles: [],
  notify: () => {},
  nav: () => {},
  aiEnabled: {},
  view: "",
  focusSeq: 0,
  setDeal: () => {},
  setCounterparty: () => {},
  setFilter: () => {},
  consumeFocus: () => {},
  refreshAi: async () => {},
  recentDeals: [],
  registerDealBar: () => () => {},
  dealBarMounted: false,
  navMode: "modules",
  navModeSource: "default",
  setNavMode: () => {},
  resetNavMode: () => {},
});

export const useApp = () => useContext(AppContext);

/** Stable mapping of nav-key → AI capability (the one a screen hosts). */
export const AI_BY_NAV: Record<string, string> = {
  docintel: "doc-intel",
  commentary: "commentary",
  risklab: "rag-overlay",         // Risk Lab hosts RAG + macro overlays
  pricinglab: "pricing-optimiser",
  cpt: "cpt",
  copilot: "copilot",
};

/**
 * True iff a nav screen's primary AI capability is enabled (or it isn't an AI screen).
 * Kept for existing callers. NOTE: navigation no longer uses it — canOpen() hides only a WHOLLY-AI
 * screen (critic correction 18), because hiding Risk Lab / Pricing Lab / Doc Intelligence / CPT /
 * Proposal Commentary would hide the human gates and figures of record they host.
 */
export function isNavEnabled(view: string, aiEnabled: Record<string, boolean>): boolean {
  const cap = AI_BY_NAV[view];
  if (!cap) return true;
  return aiEnabled[cap] !== false;
}

/**
 * True when the current identity may open the screen: it exists, a wholly-AI screen's capability
 * is not switched off, and it is inside the role scope (evaluated on the legacy scopeGroup).
 * Non-nav routes (portal, notfound) and always-allowed screens (workspace, commentary — scopeGroup
 * Overview) pass the role gate.
 */
export function canOpen(view: string, ctx: Pick<AppCtx, "aiEnabled"> & { workspace?: Workspace }): boolean {
  const m = screenMeta(view);
  if (!m) return false;
  if (m.wholeAi && m.aiCapability && ctx.aiEnabled[m.aiCapability] === false) return false;
  if (!m.nav) return true;
  if (!ctx.workspace) return true;
  return isNavItemInScope(ctx.workspace, m.scopeGroup, m.key);
}

/** Human reason a screen cannot be opened (for NavLink showDisabled). */
export function cannotOpenReason(view: string, ctx: Pick<AppCtx, "aiEnabled"> & { workspace?: Workspace }): string {
  const m = screenMeta(view);
  if (!m) return "This screen does not exist";
  if (m.wholeAi && m.aiCapability && ctx.aiEnabled[m.aiCapability] === false) {
    return `AI capability ${m.aiCapability} is switched off — see AI Governance`;
  }
  return `${m.label} is outside your role's scope`;
}

/* ============================================================================================
   URL hash routing (contract §2.7): #/<view>[/<dealRef>][?filter=…&focus=…&cp=…]
   ============================================================================================ */

export type HashRoute = { view: string; ref?: string; filter?: string; focus?: string; cp?: string; token?: string };

/** True for a "ref" that is really a filter (`all`, `stage:STAGE_3`, …). */
export function isFilterShaped(r: string | undefined | null): boolean {
  return !!r && (r === "all" || /^[a-z_]+:/i.test(r));
}

/** Parse a location hash; null when it carries no route. The view is NOT validated here. */
export function parseHash(hash: string): HashRoute | null {
  const h = (hash || "").replace(/^#/, "");
  if (!h.startsWith("/")) return null;
  const [pathPart, query = ""] = h.slice(1).split("?");
  const segs = pathPart.split("/").filter(Boolean).map((s) => { try { return decodeURIComponent(s); } catch { return s; } });
  if (segs.length === 0) return null;
  const q = new URLSearchParams(query);
  const route: HashRoute = { view: segs[0] };
  if (segs[1]) route.ref = segs[1];
  const f = q.get("filter"); if (f) route.filter = f;
  const fo = q.get("focus"); if (fo) route.focus = fo;
  const cp = q.get("cp"); if (cp) route.cp = cp;
  const tk = q.get("token"); if (tk) route.token = tk;
  return route;
}

/**
 * Build the hash for a route. The deal segment is written only for deal- and record-scoped
 * screens; book / config / counterparty screens keep the active deal in memory but not the URL.
 */
export function buildHash(view: string, ref?: string, opts?: NavOpts): string {
  let h = `#/${encodeURIComponent(view)}`;
  if (ref && writesDealToUrl(view)) h += `/${encodeURIComponent(ref)}`;
  const q = new URLSearchParams();
  if (opts?.filter) q.set("filter", opts.filter);
  if (opts?.focus) q.set("focus", opts.focus);
  if (opts?.cp) q.set("cp", opts.cp);
  const qs = q.toString();
  return qs ? `${h}?${qs}` : h;
}

/* ============================================================================================
   routeFor — every stored subject type → the screen that resolves it (contract §13, critic 11)
   ============================================================================================ */

/**
 * Where a record's link goes. `dealFromFocus`: the landing screen is deal-scoped, the route
 * carries NO deal, and the focus names the record itself — the landing page reads the record,
 * calls ctx.setDeal(record's deal) and selects it (contract §2.6 "focus wins"). A link for such a
 * route never writes the ACTIVE deal into its href (SubjectLink), so it cannot open another deal.
 */
export type Route = { view: string; ref?: string; opts?: NavOpts; dealFromFocus?: boolean };

/**
 * focus: the focus kind the id is passed as (`<kind>:<id>`); fixedFocus: a section / tab focus the
 * id is APPENDED to (`section:collections:<id>`); idIsDeal: the id IS the deal reference; idIsCp:
 * the id is a counterparty reference (→ opts.cp); deal: the landing screen is deal-scoped and needs
 * the record's deal (extra.deal) unless the focus alone identifies the record; cp: the landing
 * screen is counterparty-scoped and needs the record's counterparty (extra.cp) unless the focus
 * alone identifies the record; focusIsKey: the focus id is a shared KEY (a stage key), not a record
 * id, so it does not identify the record and the deal is required; dealRequired: the focus names the
 * record, but no read locates its deal from the id alone (the landing screen cannot resolve and
 * switch to it), so the deal is required too — without extra.deal the link renders plain text.
 */
type RouteRule = {
  view: string; focus?: string; fixedFocus?: string; idIsDeal?: boolean; idIsCp?: boolean;
  deal?: boolean; cp?: boolean; focusIsKey?: boolean; dealRequired?: boolean;
};

/**
 * Keyed on the normalised UPPER_SNAKE form of the STORED type. Audit, notifications and tasks
 * store PascalCase entity names (Application, CadCase, IpNote, …); normaliseType() maps both
 * spellings here, so `routeFor("Application", ref)` and `routeFor("APPLICATION", ref)` agree.
 */
const ROUTES: Record<string, RouteRule> = {
  APPLICATION: { view: "workspace", idIsDeal: true },
  DEAL: { view: "workspace", idIsDeal: true },
  WORKFLOW_INSTANCE: { view: "workflowtracker", idIsDeal: true },
  COUNTERPARTY: { view: "counterparties", idIsCp: true },
  OBLIGOR: { view: "counterparties", idIsCp: true },
  OWNERSHIP: { view: "counterparties", idIsCp: true },
  OWNERSHIP_ASSIGNMENT: { view: "counterparties", cp: true },
  SCREENING_HIT: { view: "counterparties", fixedFocus: "tab:screening", cp: true },
  EXTERNAL_RATING: { view: "counterparties", fixedFocus: "tab:external-ratings", cp: true },
  GROUP: { view: "groups", focus: "group" },
  NOTING: { view: "notings", focus: "noting" },
  CAD_CASE: { view: "cad", focus: "case", deal: true },
  CAD_ITEM: { view: "cad", deal: true },
  CAD_DEVIATION: { view: "cad", deal: true },
  PERFECTION_CASE: { view: "perfection", focus: "case", deal: true },
  MER_ITEM: { view: "monitoring", focus: "item", deal: true },
  COVENANT: { view: "covenants", deal: true },
  COVENANT_ACTION: { view: "covenants", deal: true },
  COVENANT_SCHEDULE: { view: "covenants", focus: "schedule", deal: true },
  // Covenants resolves a schedule's deal (scheduleOwner); an assessment has no by-id read.
  CERT_ASSESSMENT: { view: "covenants", focus: "assessment", deal: true, dealRequired: true },
  CERTIFICATE_ASSESSMENT: { view: "covenants", focus: "assessment", deal: true, dealRequired: true },
  LIMIT: { view: "limits", cp: true },
  LIMIT_NODE: { view: "limits", cp: true },
  COUNTRY_LIMIT: { view: "limits", focus: "country" },
  DEPARTMENT_LIMIT: { view: "limits", fixedFocus: "tab:department" },
  FI_TRANSACTION: { view: "limits", fixedFocus: "tab:fi" },
  EWS_SIGNAL: { view: "workspace", fixedFocus: "section:monitor", deal: true },
  COLLECTIONS_CASE: { view: "workspace", fixedFocus: "section:collections", deal: true },
  WRITE_OFF: { view: "workspace", fixedFocus: "section:collections", deal: true },
  WRITE_OFF_PROPOSAL: { view: "workspace", fixedFocus: "section:collections", deal: true },
  RATING: { view: "risklab", fixedFocus: "tab:rating", deal: true },
  RATING_REVIEW: { view: "risklab", fixedFocus: "tab:rating", deal: true },
  RATING_REVIEW_ITEM: { view: "risklab", fixedFocus: "tab:rating", deal: true },
  RERATE_FLAG: { view: "risklab", fixedFocus: "tab:rating", deal: true },
  DEAL_RERATE_FLAG: { view: "risklab", fixedFocus: "tab:rating", deal: true },
  MODEL_INSTANCE: { view: "risklab", fixedFocus: "tab:model", deal: true },
  MASTER_RECORD: { view: "masters", focus: "record" },
  RULE_PACK: { view: "rulepacks" },
  JURISDICTION_PROFILE: { view: "rulepacks" },
  PRICING_EXCEPTION: { view: "pricinglab", focus: "exception", deal: true },
  AMENDMENT: { view: "structuring", focus: "amendment", deal: true, dealRequired: true },
  FACILITY_AMENDMENT: { view: "structuring", focus: "amendment", deal: true, dealRequired: true },
  TASK: { view: "casework", focus: "task" },
  WORK_ITEM: { view: "casework", focus: "task" },
  QUERY: { view: "home", focus: "query" },
  QUERY_THREAD: { view: "home", focus: "query" },
  DOCUMENT: { view: "docintel", focus: "doc", deal: true, dealRequired: true },
  // STORED_DOCUMENT is deliberately NOT routed: it is the per-service DMS StoredDocument
  // (helix-common), whose ids are a separate id space per service — `doc:<id>` on Document
  // Intelligence would select an unrelated origination Document with the same number. It renders
  // as plain text until a screen resolves (service, id) itself.
  GENERATED_DOC: { view: "docgen", focus: "doc", deal: true },
  GENERATED_DOCUMENT: { view: "docgen", focus: "doc", deal: true },
  DOC_CHAIN: { view: "docversions", focus: "chain", deal: true },
  DOCUMENT_VERSION: { view: "docversions", deal: true },
  EXECUTION_PACKAGE: { view: "execution", focus: "package", deal: true },
  COLLATERAL: { view: "collateraljourney", focus: "holding", cp: true },
  CHARGE_FINDING: { view: "collateraljourney", cp: true },
  COLLATERAL_CHARGE_SEARCH: { view: "collateraljourney", cp: true },
  REGISTRY_ASSET: { view: "collateraljourney", cp: true },
  REVALUATION: { view: "collateraljourney", cp: true },
  COLLATERAL_REVALUATION: { view: "collateraljourney", cp: true },
  INSTRUMENT: { view: "collateraljourney", cp: true },
  INBOUND_MAIL: { view: "workspace", fixedFocus: "section:documents", deal: true },
  INBOUND_MAIL_ITEM: { view: "workspace", fixedFocus: "section:documents", deal: true },
  WORKFLOW_STAGE: { view: "workflowtracker", focus: "stage", deal: true, focusIsKey: true },
  EXPORT_BATCH: { view: "exports", focus: "batch" },
  NOTIFICATION: { view: "notifications", focus: "message" },
  RISK_NOTE: { view: "risknotes", deal: true },
  RAROC_CASE: { view: "raroccase", focus: "case" },
  IP_NOTE: { view: "ipnotes", focus: "note" },
  SCF_PROGRAMME: { view: "scf", focus: "programme" },
  SCF_PROGRAM: { view: "scf", focus: "programme" },
  ASR: { view: "bankingasr", focus: "asr", deal: true },
  BANKING_ASR: { view: "bankingasr", focus: "asr", deal: true },
  ICR_REVIEW: { view: "icrcountry", focus: "review" },
  ICR_COUNTRY_REVIEW: { view: "icrcountry", focus: "review" },
  ESCROW: { view: "escrow", focus: "account" },
  ESCROW_ACCOUNT: { view: "escrow", focus: "account" },
  ARTIFACT: { view: "monitoringartifacts", focus: "artifact" },
  MONITORING_ARTIFACT: { view: "monitoringartifacts", focus: "artifact" },
  SRM_REVIEW: { view: "srm", focus: "review" },
  COI: { view: "coi", deal: true },
  COI_DECLARATION: { view: "coi", deal: true },
  ANNEXURE: { view: "annexures", deal: true },
  PROJECTION: { view: "projections", deal: true },
  PROJECTION_VERSION: { view: "projections", fixedFocus: "tab:versions", deal: true },
  SPREAD: { view: "spreading", deal: true },
  SPREAD_CELL: { view: "spreading", deal: true },
  PROPOSAL_COMMENTARY: { view: "commentary", deal: true },
  CONDITION_PRECEDENT: { view: "disbursement", deal: true },
  DISBURSEMENT: { view: "disbursement", deal: true },
  REPAYMENT: { view: "disbursement", deal: true },
  PF_MILESTONE: { view: "disbursement", deal: true },
  PROPOSED_FACILITY: { view: "workspace", deal: true },
  FACILITY: { view: "workspace", deal: true },
  INFORMATION_MEMORANDUM: { view: "syndicationim", deal: true },
  SYNDICATION_INVITATION: { view: "syndication", deal: true },
  SECONDARY_TRANSFER: { view: "syndication", deal: true },
  SYNDICATION_FEED_BATCH: { view: "syndication", deal: true },
  CORRECTIVE_ACTION: { view: "exceptions", deal: true },
  LLM_CAPABILITY: { view: "governance", focus: "capability" },
  LLM_CONFIG: { view: "llmconfig" },
  PORTFOLIO: { view: "dashboard" },
  EXPOSURE: { view: "customer360", idIsDeal: true },
};

/** PascalCase or UPPER_SNAKE → UPPER_SNAKE ("CadCase" → "CAD_CASE", "IpNote" → "IP_NOTE"). */
export function normaliseType(type: string): string {
  return String(type || "").trim()
    .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
    .replace(/[\s-]+/g, "_")
    .toUpperCase();
}

/**
 * The screen that resolves a stored subject → {view, ref?, opts?, dealFromFocus?} for
 * ctx.nav(view, ref, opts), or null. It NEVER lets a link fall back to the active deal or the
 * active counterparty for a record it cannot place (contract §13.1 / §13.4):
 *  - a deal-scoped landing gets `ref = extra.deal`; without it, the route is returned only when the
 *    focus alone identifies the record (`case:<id>`, `doc:<id>` …) and is marked dealFromFocus —
 *    the landing page resolves the record's deal; otherwise (a section / tab focus, no focus, or a
 *    shared stage key) it returns null and SubjectLink renders the plain reference;
 *  - a counterparty-scoped landing gets `opts.cp = extra.cp` on the same terms;
 *  - a fixedFocus carries the id (`section:collections:7`, `tab:rating:42`), so the row keeps its
 *    identity: useFocus("section") yields "collections:7" — split it with focusTarget().
 */
export function routeFor(type: string | null | undefined, id: string | number | null | undefined,
                         extra?: { deal?: string | null; cp?: string | null }): Route | null {
  if (!type) return null;
  const rule = ROUTES[normaliseType(type)];
  if (!rule) return null;
  const sid = id == null ? "" : String(id);
  const deal = extra?.deal || undefined;
  const cpRef = extra?.cp || undefined;
  const opts: NavOpts = {};
  let ref: string | undefined;
  let dealFromFocus = false;
  // Does the focus alone name THIS record?
  const identifying = !!rule.focus && !!sid && !rule.focusIsKey && !rule.dealRequired;
  if (rule.idIsDeal) {
    if (!sid) return null;
    ref = sid;
  } else if (rule.deal) {
    if (deal) ref = deal;
    else if (identifying) dealFromFocus = true;
    else return null;
  }
  if (rule.idIsCp && sid) opts.cp = sid;
  else if (rule.cp) {
    if (cpRef) opts.cp = cpRef;
    else if (!identifying) return null;
  }
  if (rule.fixedFocus) opts.focus = sid ? `${rule.fixedFocus}:${sid}` : rule.fixedFocus;
  else if (rule.focus && sid) opts.focus = `${rule.focus}:${sid}`;
  const route: Route = { view: rule.view, ref, opts: Object.keys(opts).length ? opts : undefined };
  if (dealFromFocus) route.dealFromFocus = true;
  return route;
}

/**
 * Split a consumed focus value into the section / tab name and the record id it carries:
 * focusTarget("collections:7") → {name: "collections", id: "7"}; focusTarget("rating") →
 * {name: "rating"}. Use it on the value useFocus("section" | "tab") returns.
 */
export function focusTarget(value?: string | null): { name?: string; id?: string } {
  if (!value) return {};
  const i = value.indexOf(":");
  return i < 0 ? { name: value } : { name: value.slice(0, i), id: value.slice(i + 1) || undefined };
}

/** Master types that have a dedicated screen (contract §13.1). Everything else is Master Data. */
const MASTER_SCREENS: Record<string, { view: string; focus?: string }> = {
  MODEL_DEFINITION: { view: "modelbuilder" },
  FINANCIAL_TEMPLATE: { view: "formulabuilder" },
  SCORING_APPROVAL_POLICY: { view: "approvalrules" },
  BORROWER_PROFILE_POLICY: { view: "borrowerprofilepolicy" },
  AI_GOVERNANCE: { view: "governance", focus: "capability" },
  REPORT_DEFINITION: { view: "reportbuilder", focus: "definition" },
};

/**
 * The screen that owns a master record. AI_GOVERNANCE passes the record KEY as `capability:<key>`
 * and REPORT_DEFINITION the id as `definition:<id>`; every other type opens Master Data focused
 * on `type:<MASTER_TYPE>`.
 */
export function routeForMaster(type: string, id?: string | number | null, recordKey?: string | null): Route {
  const t = String(type || "").toUpperCase();
  const dedicated = MASTER_SCREENS[t];
  if (dedicated) {
    const key = dedicated.focus === "capability" ? recordKey : id;
    return { view: dedicated.view, opts: dedicated.focus && key != null && key !== "" ? { focus: `${dedicated.focus}:${key}` } : undefined };
  }
  return { view: "masters", opts: { focus: `type:${t}` } };
}

export const ACTORS = [
  "demo.user",
  "rm.user",
  // RM_HEAD: reassigns a borrower (or an RM's whole book) when its owning RM is unavailable or has left.
  "rm.head",
  "analyst.user",
  "credit.officer",
  "credit.committee",
  "compliance.officer",
  "credit.ops",
  "treasury.ops",
  "loan.ops",
  "loan.checker",
  "cad.maker",
  "lie.engineer",
  "portfolio.manager",
  "cro",
  // CREDIT_HEAD (BDB H.5): pulls / resumes the automated-decision kill switch with the CRO (a second person approves).
  "credit.head",
  // Rule-pack sign-off personas (POLICY_APPROVER / MODEL_RISK). demo.user holds neither on purpose.
  "policy.officer",
  "model.risk.officer",
  // Access administrator (ACCESS_ADMIN, Theme R): unlocks a locked sign-in, reads User Access & Activity.
  "config.admin",
];
