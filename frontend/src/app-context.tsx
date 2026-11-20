import { createContext, useContext } from "react";
import { screenMeta, writesDealToUrl } from "./screens";
import { isNavItemInScope, type Workspace } from "./role-scope";

/**
 * Navigation options. Each has its OWN channel (docs/UI-CONTRACT.md §2.5–2.6):
 *  - filter  a book filter, `all` or `<dim>:<value>` (Exposures dims stage|segment|grade|
 *            jurisdiction|status|name|counterparty; Deals accepts counterparty:<ref>).
 *            A filter NEVER touches the active deal.
 *  - focus   `<kind>:<id>` consumed once by useFocus(kind) to preselect a record / tab / section.
 *  - cp      a counterparty reference for counterparty-scoped screens.
 */
export type NavOpts = { filter?: string; focus?: string; cp?: string };

/**
 * nav(view, ref?, opts?). `ref` undefined keeps the active deal; a string sets it; "" clears it.
 * A ref shaped like a filter (`all` or `<word>:<x>`) is rerouted to opts.filter with a console
 * warning — the permanent guard against the Dashboard/MIS filter-in-ref defect.
 */
export type Nav = (view: string, ref?: string, opts?: NavOpts) => void;

/** true / "err" = error toast; "sod" = governance refusal (HumanBadge prefix, 7 s); "ok" / omitted = success. */
export type NotifyKind = boolean | "err" | "sod" | "ok";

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
  /** Re-fetch governance.resolved() so nav and AI controls follow an approved toggle at once. */
  refreshAi: () => Promise<void>;
  /**
   * The configured LLM provider from the governed chokepoint: "none" on the shipped default
   * (no model is ever called), a provider name when live, null when it could not be read,
   * undefined while loading. The PageHeader AI lane follows it (critic correction 20).
   */
  llmProvider?: string | null;
  /** Most-recent-first deal references (max 8). */
  recentDeals: string[];
  /** The resolved role workspace (role-scope.ts), for canOpen. */
  workspace?: Workspace;
  /** DealContextBar registers while mounted; the topbar hides its deal chip only then. */
  registerDealBar: () => () => void;
  dealBarMounted: boolean;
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

export type Route = { view: string; ref?: string; opts?: NavOpts };

/**
 * focus: the focus kind the id is passed as (`<kind>:<id>`); idIsDeal: the id IS the deal
 * reference; idIsCp: the id is a counterparty reference/id (→ opts.cp); deal: the screen needs a
 * deal, taken from extra.deal when given (else the page resolves it).
 */
type RouteRule = { view: string; focus?: string; fixedFocus?: string; idIsDeal?: boolean; idIsCp?: boolean; deal?: boolean };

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
  OWNERSHIP_ASSIGNMENT: { view: "counterparties" },
  SCREENING_HIT: { view: "counterparties", fixedFocus: "tab:screening" },
  EXTERNAL_RATING: { view: "counterparties", fixedFocus: "tab:external-ratings" },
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
  CERT_ASSESSMENT: { view: "covenants", focus: "assessment", deal: true },
  CERTIFICATE_ASSESSMENT: { view: "covenants", focus: "assessment", deal: true },
  LIMIT: { view: "limits" },
  LIMIT_NODE: { view: "limits" },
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
  AMENDMENT: { view: "structuring", focus: "amendment", deal: true },
  FACILITY_AMENDMENT: { view: "structuring", focus: "amendment", deal: true },
  TASK: { view: "casework", focus: "task" },
  WORK_ITEM: { view: "casework", focus: "task" },
  QUERY: { view: "home", focus: "query" },
  QUERY_THREAD: { view: "home", focus: "query" },
  DOCUMENT: { view: "docintel", focus: "doc", deal: true },
  STORED_DOCUMENT: { view: "docintel", focus: "doc", deal: true },
  GENERATED_DOC: { view: "docgen", focus: "doc", deal: true },
  GENERATED_DOCUMENT: { view: "docgen", focus: "doc", deal: true },
  DOC_CHAIN: { view: "docversions", focus: "chain", deal: true },
  DOCUMENT_VERSION: { view: "docversions", deal: true },
  EXECUTION_PACKAGE: { view: "execution", focus: "package", deal: true },
  COLLATERAL: { view: "collateraljourney", focus: "holding" },
  CHARGE_FINDING: { view: "collateraljourney" },
  COLLATERAL_CHARGE_SEARCH: { view: "collateraljourney" },
  REGISTRY_ASSET: { view: "collateraljourney" },
  REVALUATION: { view: "collateraljourney" },
  COLLATERAL_REVALUATION: { view: "collateraljourney" },
  INSTRUMENT: { view: "collateraljourney" },
  INBOUND_MAIL: { view: "workspace", fixedFocus: "section:documents", deal: true },
  INBOUND_MAIL_ITEM: { view: "workspace", fixedFocus: "section:documents", deal: true },
  WORKFLOW_STAGE: { view: "workflowtracker", focus: "stage", deal: true },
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
 * The screen that resolves a stored subject. Returns {view, ref?, opts?} for ctx.nav(view, ref, opts),
 * or null when the type has no screen. When a type needs a deal and none is supplied (extra.deal),
 * the route carries no ref and the page resolves it from the focused record (critic correction 12).
 */
export function routeFor(type: string | null | undefined, id: string | number | null | undefined,
                         extra?: { deal?: string }): Route | null {
  if (!type) return null;
  const rule = ROUTES[normaliseType(type)];
  if (!rule) return null;
  const sid = id == null ? "" : String(id);
  const opts: NavOpts = {};
  let ref: string | undefined;
  if (rule.idIsDeal && sid) ref = sid;
  else if (rule.deal && extra?.deal) ref = extra.deal;
  if (rule.idIsCp && sid) opts.cp = sid;
  if (rule.fixedFocus) opts.focus = rule.fixedFocus;
  else if (rule.focus && sid) opts.focus = `${rule.focus}:${sid}`;
  return { view: rule.view, ref, opts: Object.keys(opts).length ? opts : undefined };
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
  // Rule-pack sign-off personas (POLICY_APPROVER / MODEL_RISK). demo.user holds neither on purpose.
  "policy.officer",
  "model.risk.officer",
];
