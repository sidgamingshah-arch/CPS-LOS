import { loadNomenclature, term, useNomenclature } from "./nomenclature";
import { prefetchFieldPolicies, refreshFieldPolicies } from "./field-policy";
import React, { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AppContext, canOpen, cannotOpenReason, buildHash, parseHash, isFilterShaped,
  type AppCtx, type NavOpts, type NotifyKind,
} from "./app-context";
import { auth, governance, llm, LLM_CHANGED_EVENT, masters, origination, setAuthToken } from "./api";
import {
  resolveWorkspace, resolveNavMode, parseRoleWorkspaceMaster, isNavItemInScope, isNavMode,
  quickAccessKeys, mayOriginate, QUICK_ACCESS_MAX,
  type NavMode, type RoleWorkspaceMap, type Workspace,
} from "./role-scope";
import {
  SCREENS, screenMeta, isScreen, type ScreenMeta,
  CASE_WIDE, RETIRED_HUBS, hubRedirect, isHubKey, isStageKey, journeyOf, stageEntry, stageLabel, stageOf, type StageKey,
  aliasHash, aliasTarget, isWorkbenchKey, lastTab, paletteEntries, rememberTab, shortcutTarget,
  workbenchMeta, workbenchOf, workbenchShortcuts, workbenchTabs, workbenchesByTier, type Workbench,
} from "./screens";
import {
  Toast, ConfirmHost, PageHeader, RequireDeal,
  EmptyState, NavLink, Badge, Button, Modal, ensureDealInCache, toastKind, trapDialog, useAsync, type ToastMsg,
} from "./ui";
import { useCaseState } from "./case-state";
import { CaseFrameContext, type CaseFrameValue } from "./case-frame-context";
import { CaseFrame, CaseNavSection, caseOpenTarget } from "./case-frame";
import WorkbenchTabs from "./workbench-tabs";
import WorkbenchPanes from "./workbench-split";
import CommandPalette from "./CommandPalette";
import CopilotDock from "./CopilotDock";
import Login from "./pages/Login";
import RoleDashboard from "./pages/RoleDashboard";
import Portal from "./pages/Portal";
import PostureChip from "./pages/PostureChip";
import NotificationBell from "./notification-center";
import { ShellIcon } from "./shell-icons";
import { prefetchAllCodes } from "./code-values";
import { qk, queryClient, refetchAfterSignIn, resetForIdentity, useAuthMode, SESSION_REFUSED_EVENT } from "./query";
import {
  CP_KEY, REF_KEY, VIEW_KEY, clearSession, recentDealsOf, sessionDel, sessionGet, sessionIdentity, sessionSet,
  sessionToken, setSessionIdentity, writeRecentDeals,
} from "./session";

/*
 * Pages load on first use (docs/WORKBENCH-IA-PLAN.md wave W0). Every page below is its own chunk, fetched the
 * first time its route renders, behind the ONE Suspense boundary around the page area (renderView). The shell
 * stays in the entry chunk: Login, My Workspace (RoleDashboard, the landing), the counterparty portal, the case
 * frame, the rail and screens panel, the palette, the notification bell and the Credit Intel dock.
 */
const Dashboard = lazy(() => import("./pages/Dashboard"));
const RulePacks = lazy(() => import("./pages/RulePacks"));
const CalibrationPreview = lazy(() => import("./pages/CalibrationPreview"));
const Governance = lazy(() => import("./pages/Governance"));
const Disbursement = lazy(() => import("./pages/Disbursement"));
const Counterparties = lazy(() => import("./pages/Counterparties"));
const Deals = lazy(() => import("./pages/Deals"));
const DealWorkspace = lazy(() => import("./pages/DealWorkspace"));
const DecisionCockpit = lazy(() => import("./pages/DecisionCockpit"));
const AuditLog = lazy(() => import("./pages/AuditLog"));
const Copilot = lazy(() => import("./pages/Copilot"));
const Mis = lazy(() => import("./pages/Mis"));
const Customer360 = lazy(() => import("./pages/Customer360"));
const Exposures = lazy(() => import("./pages/Exposures"));
const Cad = lazy(() => import("./pages/Cad"));
const Perfection = lazy(() => import("./pages/Perfection"));
const Monitoring = lazy(() => import("./pages/Monitoring"));
const MonitoringArtifacts = lazy(() => import("./pages/MonitoringArtifacts"));
const Escrow = lazy(() => import("./pages/Escrow"));
const GlobalCashflow = lazy(() => import("./pages/GlobalCashflow"));
const Exceptions = lazy(() => import("./pages/Exceptions"));
const Srm = lazy(() => import("./pages/Srm"));
const Limits = lazy(() => import("./pages/Limits"));
const Masters = lazy(() => import("./pages/Masters"));
const MemoTemplates = lazy(() => import("./pages/MemoTemplates"));
const PolicyLibrary = lazy(() => import("./pages/PolicyLibrary"));
const DataProtection = lazy(() => import("./pages/DataProtection"));
const DecisionMemory = lazy(() => import("./pages/DecisionMemory"));
const CompanyIntel = lazy(() => import("./pages/CompanyIntel"));
const Opportunities = lazy(() => import("./pages/Opportunities"));
const DataConnectors = lazy(() => import("./pages/DataConnectors"));
const ThirdPartyReports = lazy(() => import("./pages/ThirdPartyReports"));
const BorrowerProfilePolicy = lazy(() => import("./pages/BorrowerProfilePolicy"));
const LlmConfig = lazy(() => import("./pages/LlmConfig"));
const LlmUsage = lazy(() => import("./pages/LlmUsage"));
const Structuring = lazy(() => import("./pages/Structuring"));
const Scf = lazy(() => import("./pages/Scf"));
const Syndication = lazy(() => import("./pages/Syndication"));
const SyndicationIm = lazy(() => import("./pages/SyndicationIm"));
const DocIntel = lazy(() => import("./pages/DocIntel"));
const RiskLab = lazy(() => import("./pages/RiskLab"));
const RiskNotes = lazy(() => import("./pages/RiskNotes"));
const CreditProposal = lazy(() => import("./pages/CreditProposal"));
const DocCompare = lazy(() => import("./pages/DocCompare"));
const ApprovalRules = lazy(() => import("./pages/ApprovalRules"));
const DocGen = lazy(() => import("./pages/DocGen"));
const Execution = lazy(() => import("./pages/Execution"));
const Commentary = lazy(() => import("./pages/Commentary"));
const Covenants = lazy(() => import("./pages/Covenants"));
const PricingLab = lazy(() => import("./pages/PricingLab"));
const RarocCase = lazy(() => import("./pages/RarocCase"));
const Spreading = lazy(() => import("./pages/Spreading"));
const Exports = lazy(() => import("./pages/Exports"));
const IntegrationHub = lazy(() => import("./pages/IntegrationHub"));
const Groups = lazy(() => import("./pages/Groups"));
const Cpt = lazy(() => import("./pages/Cpt"));
const WorkflowTracker = lazy(() => import("./pages/WorkflowTracker"));
const Casework = lazy(() => import("./pages/Casework"));
const TatReports = lazy(() => import("./pages/TatReports"));
const ReportBuilder = lazy(() => import("./pages/ReportBuilder"));
const RatingTransitions = lazy(() => import("./pages/RatingTransitions"));
const RarocRollup = lazy(() => import("./pages/RarocRollup"));
const CompanyRating = lazy(() => import("./pages/CompanyRating"));
const ModelBuilder = lazy(() => import("./pages/ModelBuilder"));
const FormulaBuilder = lazy(() => import("./pages/FormulaBuilder"));
const Projections = lazy(() => import("./pages/Projections"));
const Assessment = lazy(() => import("./pages/Assessment"));
const Committee = lazy(() => import("./pages/Committee"));
const Coi = lazy(() => import("./pages/Coi"));
const DrawingPower = lazy(() => import("./pages/DrawingPower"));
const Notifications = lazy(() => import("./pages/Notifications"));
const Notings = lazy(() => import("./pages/Notings"));
const Annexures = lazy(() => import("./pages/Annexures"));
const IpNotes = lazy(() => import("./pages/IpNotes"));
const BankingAsr = lazy(() => import("./pages/BankingAsr"));
const SourceFeeds = lazy(() => import("./pages/SourceFeeds"));
const IcrCountryReview = lazy(() => import("./pages/IcrCountryReview"));
const RatingQuestionnaire = lazy(() => import("./pages/RatingQuestionnaire"));
const CollateralJourney = lazy(() => import("./pages/CollateralJourney"));
const DocVersions = lazy(() => import("./pages/DocVersions"));
const RatingModifiers = lazy(() => import("./pages/RatingModifiers"));

/**
 * The shell. Navigation, the command palette, the workbench tab strip and every page title are derived
 * from the screen registry (screens.ts) and its workbenches (workbenches.ts). Routing is hash-first
 * (contract §2.7):
 *   #/<view>[/<dealRef>][?filter=…&focus=…&cp=…]
 * parsed on boot (overriding localStorage), pushed on a view change so Back works, replaced on a
 * deal / filter / focus change within a view. The screen key is the canonical route; #/wb-<key>[/<ref>]
 * is an alias that resolves to the workbench's tab for this reader (the tab last used there, else its
 * first openable one) and REPLACES itself with that tab's route, so the address bar always ends on a
 * screen. #/portal?token=… (or the legacy ?token=) renders the
 * counterparty portal in an EXTERNAL shell: no Login, sidebar, topbar, copilot dock or internal
 * identity, and the internal Bearer token is never installed (critic correction 3).
 */

/** Routed screens (key → element). `workspace` and `notfound` are handled in renderView. */
const ROUTES: Record<string, () => React.ReactElement> = {
  home: () => <RoleDashboard />,
  dashboard: () => <Dashboard />,
  copilot: () => <Copilot />,
  counterparties: () => <Counterparties />,
  groups: () => <Groups />,
  cpt: () => <Cpt />,
  sourcefeeds: () => <SourceFeeds />,
  ipnotes: () => <IpNotes />,
  deals: () => <Deals />,
  structuring: () => <Structuring />,
  spreading: () => <Spreading />,
  docintel: () => <DocIntel />,
  bankingasr: () => <BankingAsr />,
  collateraljourney: () => <CollateralJourney />,
  scf: () => <Scf />,
  syndication: () => <Syndication />,
  syndicationim: () => <SyndicationIm />,
  risklab: () => <RiskLab />,
  ratingquestionnaire: () => <RatingQuestionnaire />,
  ratingmodifiers: () => <RatingModifiers />,
  projections: () => <Projections />,
  assessment: () => <Assessment />,
  risknotes: () => <RiskNotes />,
  pricinglab: () => <PricingLab />,
  raroccase: () => <RarocCase />,
  creditproposal: () => <CreditProposal />,
  commentary: () => <Commentary />,
  annexures: () => <Annexures />,
  doccompare: () => <DocCompare />,
  cockpit: () => <DecisionCockpit />,
  committee: () => <Committee />,
  coi: () => <Coi />,
  notings: () => <Notings />,
  cad: () => <Cad />,
  docgen: () => <DocGen />,
  docversions: () => <DocVersions />,
  execution: () => <Execution />,
  perfection: () => <Perfection />,
  disbursement: () => <Disbursement />,
  drawingpower: () => <DrawingPower />,
  limits: () => <Limits />,
  icrcountry: () => <IcrCountryReview />,
  monitoring: () => <Monitoring />,
  covenants: () => <Covenants />,
  srm: () => <Srm />,
  monitoringartifacts: () => <MonitoringArtifacts />,
  escrow: () => <Escrow />,
  exceptions: () => <Exceptions />,
  customer360: () => <Customer360 />,
  exposures: () => <Exposures />,
  globalcashflow: () => <GlobalCashflow />,
  mis: () => <Mis />,
  reportbuilder: () => <ReportBuilder />,
  ratingtransitions: () => <RatingTransitions />,
  companyrating: () => <CompanyRating />,
  rarocrollup: () => <RarocRollup />,
  exports: () => <Exports />,
  casework: () => <Casework />,
  workflowtracker: () => <WorkflowTracker />,
  tatreports: () => <TatReports />,
  rulepacks: () => <RulePacks />,
  calibrationpreview: () => <CalibrationPreview />,
  masters: () => <Masters />,
  memotemplates: () => <MemoTemplates />,
  policylibrary: () => <PolicyLibrary />,
  dataprotection: () => <DataProtection />,
  decisionmemory: () => <DecisionMemory />,
  companyintel: () => <CompanyIntel />,
  opportunities: () => <Opportunities />,
  dataconnectors: () => <DataConnectors />,
  thirdpartyreports: () => <ThirdPartyReports />,
  borrowerprofilepolicy: () => <BorrowerProfilePolicy />,
  modelbuilder: () => <ModelBuilder />,
  formulabuilder: () => <FormulaBuilder />,
  approvalrules: () => <ApprovalRules />,
  governance: () => <Governance />,
  llmconfig: () => <LlmConfig />,
  llmusage: () => <LlmUsage />,
  integrationhub: () => <IntegrationHub />,
  notifications: () => <Notifications />,
  audit: () => <AuditLog />,
  portal: () => <Portal />,
  // The five stage hubs are retired (docs/WORKBENCH-IA-PLAN.md W2): their status and readiness are the case frame's
  // stage summary strip, and a `#/stage-<x>` link redirects to that stage's landing (redirectTarget below).
};

/** The page area while a page's chunk loads: an empty, busy block that holds the page's place (no text). */
const PageLoading = () => <div className="page-loading" aria-busy="true" />;

/**
 * Warm the page chunks once the shell is up. Pages load on first use (W0), and a page whose chunk has not arrived
 * yet shows the quiet placeholder — never the PREVIOUS page under the new title (the page area's Suspense is keyed
 * by the view, see renderView). Fetching every page chunk while the browser is idle makes that placeholder rare.
 * Skipped when the reader asked to save data; failures are ignored (the page still loads on first use).
 */
const PAGE_CHUNKS = import.meta.glob("./pages/*.tsx");
let pagesWarmed = false;
function warmPageChunks() {
  if (pagesWarmed) return;
  pagesWarmed = true;
  // The dev server serves pages unbundled: warming every page there means thousands of module requests per load.
  // Production builds (one chunk per page) are what warming is for.
  if (import.meta.env.DEV) return;
  const conn = (navigator as unknown as { connection?: { saveData?: boolean } }).connection;
  if (conn?.saveData) return;
  const queue = Object.values(PAGE_CHUNKS);
  const idle = (cb: () => void) => {
    const ric = (window as unknown as { requestIdleCallback?: (f: () => void, o?: { timeout: number }) => number }).requestIdleCallback;
    if (ric) ric(cb, { timeout: 2000 }); else window.setTimeout(cb, 200);
  };
  const next = () => {
    const batch = queue.splice(0, 4);
    if (batch.length === 0) return;
    Promise.allSettled(batch.map((load) => (load as () => Promise<unknown>)())).then(() => idle(next));
  };
  idle(next);
}

/*
 * Portal is owned by another unit; until it declares these props it ignores them. The shell
 * passes the parsed token as a prop (critic correction 3) AND keeps the legacy ?token= form in
 * the URL so the current Portal's own parser finds it either way.
 */
const PortalScreen = Portal as unknown as React.ComponentType<{ external?: boolean; token?: string }>;

/** The gateway's statement about SSO on GET /auth/mode (GatewayAuthController `identityProvider`). */
type GatewayIdentityProvider = { configured?: boolean; enforced?: boolean; kind?: string | null; reason?: string };

/**
 * DEMO ENVIRONMENT banner (REVIEW-ASSESSMENT P0-2a/b/g, demo slice). Non-dismissable, role=status.
 * Hidden ONLY when the gateway STATES a real identity provider is configured AND enforced: securityMode
 * oidc / ldap with `identityProvider.configured` (the gateway's config names a JWKS / issuer / LDAP
 * directory) and `identityProvider.enforced` (it observed config-service refuse a token-less read).
 * securityMode alone is the gateway's own property and needs no IdP at all (KNOWN-DEFECTS refute minor
 * 12), and `enforced` (helix.auth.mode) is ignored under oidc / ldap — neither is the signal. Shown while
 * the read is in flight, when it fails, and when the gateway says nothing about an IdP — the banner never
 * disappears on an error or a silence. The gateway's own reason is quoted as reported.
 */
function DemoBanner() {
  const q = useAuthMode();
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (!boxRef.current?.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDown); document.removeEventListener("keydown", onKey); };
  }, [open]);
  const sec = String(q.data?.securityMode ?? "").toLowerCase();
  const idp = (q.data as { identityProvider?: GatewayIdentityProvider } | null | undefined)?.identityProvider;
  const idpEnforced = (sec === "oidc" || sec === "ldap") && idp?.configured === true && idp?.enforced === true;
  if (idpEnforced) return null;
  const mode = q.data?.mode ? String(q.data.mode).toUpperCase() : null;
  const modeText = q.error
    ? "Gateway auth mode could not be read"
    : !q.data ? "Gateway auth mode: reading…"
      : (sec === "oidc" || sec === "ldap")
        ? `Security mode ${sec.toUpperCase()} is set, but the gateway does not confirm an enforced identity provider${idp?.reason ? ` (${idp.reason})` : ""}`
        : mode === "PERMISSIVE" ? "Gateway auth mode PERMISSIVE: requests without a token are accepted"
          : mode ? `Gateway auth mode ${mode}${q.data.enforced ? ": every request needs a token" : ""}` : "Gateway auth mode not stated";
  // The short warning the pill itself carries whenever the gateway does not require a token — it is never only behind
  // the click: a permissive, unreadable or unconfirmed gateway is said on the bar, in words.
  const warning = q.error ? "Auth mode unread"
    : !q.data ? null
      : (sec === "oidc" || sec === "ldap") ? "IdP not confirmed"
        : mode === "PERMISSIVE" ? "No token required"
          : mode && q.data.enforced ? null : "Auth mode not stated";
  const idpState = !idp ? "not-stated" : idp.configured !== true ? "not-configured" : idp.enforced === true ? "enforced" : "not-enforced";
  return (
    <div className={`demo-banner demo-pill-box mode-bar${warning ? " warn" : ""}`} ref={boxRef} role="status" aria-live="polite"
      data-gateway-mode={mode ?? (q.error ? "unreadable" : "unknown")} data-identity-provider={idpState}>
      <button type="button" className="demo-pill" aria-expanded={open} aria-controls="demo-notice"
        title={`DEMO ENVIRONMENT — ${modeText}. This deployment is not a production environment.`}
        onClick={() => setOpen((o) => !o)}>
        <ShellIcon name="info" />
        <b className="demo-banner-tag">DEMO<span className="demo-banner-tag-tail"> ENVIRONMENT</span></b>
      </button>
      <span className="mode-bar-text">Fictional data and shared demo logins: nothing here reaches a live system.</span>
      {warning && <span className="demo-pill-warn">{warning}</span>}
      <div id="demo-notice" className="demo-notice" hidden={!open}>
        <div className="demo-notice-title">Demo environment</div>
        <ul className="demo-banner-text">
          <li>Fictional data</li>
          <li>Demo logins (shared demo password)</li>
          <li>{modeText}</li>
        </ul>
        <div className="small muted">Security mode: {sec || "not stated"}. This deployment is not a production environment.</div>
      </div>
    </div>
  );
}

/**
 * The signed-in person, behind their avatar (docs/NAV-REDESIGN.md §2.5): who they are and their roles, the navigation
 * mode (By case / By module, and Reset while an explicit choice is stored) and Logout. The panel stays in the DOM
 * (hidden) so its state is readable; it opens on a click and closes on Escape, a click outside or a choice.
 */
function UserMenu({ actor, roles, navMode, explicit, setNavMode, resetNavMode, onLogout }: {
  actor: string; roles: string[]; navMode: NavMode; explicit: boolean;
  setNavMode: (m: NavMode) => void; resetNavMode: () => void; onLogout: () => void;
}) {
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement>(null);
  const btnRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (!boxRef.current?.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); btnRef.current?.focus(); } };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDown); document.removeEventListener("keydown", onKey); };
  }, [open]);
  const initials = actor.split(/[^a-z0-9]+/i).filter(Boolean).slice(0, 2).map((w) => w.charAt(0).toUpperCase()).join("") || "?";
  // "CREDIT_OFFICER" → "Credit officer"; a short code stays an acronym ("RM", "CAD", "LIE").
  const roleText = (r: string) => (r.length <= 3 ? r.toUpperCase()
    : r.replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase()));
  return (
    <div className="topbar-actor user-menu" ref={boxRef}
      title={`Verified identity from your login token — drives every SoD check${roles.length ? ` · roles: ${roles.join(", ")}` : ""}`}>
      <button type="button" ref={btnRef} className="user-menu-btn" aria-expanded={open} aria-controls="user-menu-pop"
        aria-label={`Signed in as ${actor}. Open the account menu`} onClick={() => setOpen((o) => !o)}>
        <span className="avatar" aria-hidden="true">{initials}</span>
        <span className="user-menu-who">
          <span className="mono ta-name">{actor}</span>
          {roles.length > 0 && <span className="user-menu-role">{roleText(roles[0])}{roles.length > 1 ? ` +${roles.length - 1}` : ""}</span>}
        </span>
        <span className="user-menu-chev" aria-hidden="true">▾</span>
      </button>
      <div id="user-menu-pop" className="user-menu-pop" hidden={!open}>
        <div className="user-menu-id">
          <span className="ta-label">Signed in as</span> <b className="mono">{actor}</b>
          {roles.length > 0 && (
            <div className="ta-roles">{roles.map((r) => <Badge key={r} kind="info">{r.replace(/_/g, " ")}</Badge>)}</div>
          )}
        </div>
        {/* The mode toggle (§2.1): By case / By module, per actor; Reset while an explicit choice is stored. */}
        <div className="nav-mode" role="group" aria-label="Navigation">
          <span className="nav-mode-label">Navigation</span>
          <Button size="sm" kind="subtle" ariaPressed={navMode === "case"} onClick={() => setNavMode("case")} title="By case">
            <span className="nav-mode-long">By case</span>
          </Button>
          <Button size="sm" kind="subtle" ariaPressed={navMode === "modules"} onClick={() => setNavMode("modules")} title="By module">
            <span className="nav-mode-long">By module</span>
          </Button>
          {explicit && (
            <span className="nav-mode-reset"><Button size="sm" kind="subtle" onClick={resetNavMode}>Reset to my role&apos;s default</Button></span>
          )}
        </div>
        <div className="user-menu-foot">
          <button type="button" className="cmdk-btn" onClick={onLogout}>Logout</button>
        </div>
      </div>
    </div>
  );
}

/* ---- tiny localStorage helpers (best-effort; never throw) ---- */
const lsGet = (k: string, fallback: string) => {
  try { return localStorage.getItem(k) ?? fallback; } catch { return fallback; }
};
const lsSet = (k: string, v: string) => { try { localStorage.setItem(k, v); } catch { /* ignore */ } };
const lsDel = (k: string) => { try { localStorage.removeItem(k); } catch { /* ignore */ } };
/* The session — token, identity, this tab's screen / deal / counterparty and last workbench tabs — is per TAB
   (session.ts, SEC-05: memory + sessionStorage, never localStorage); a logout clears only this tab's. Pure
   UI-preference keys (helix.nav.*, helix.dt.*, helix.copilot.*) are identity-free and stay in localStorage; recent
   deals are a per-actor map there (session.ts RECENT_DEALS_KEY), so they survive the logout and never show to
   another actor. */
const RECENT_MAX = 8;
/** The screens panel's collapsed tiers ({tier: collapsed}); v3 since the tree lists workbench tiers, not display groups. */
const NAV_COLLAPSE_KEY = "helix.nav.collapsed.v3";
/** The tier the screens panel opens with (besides the open screen's own tier). */
const HOME_TIER = "Personal & Pipeline";

/* ---- navigation mode (case navigator, contract §2.7): a PER-ACTOR preference, never part of the URL ----
   helix.nav.mode = JSON {[actor]: "case" | "modules"}. Deliberately NOT in SESSION_KEYS: an actor's choice
   survives that actor's logout and never applies to another actor. Every read and write is best-effort. */
const NAV_MODE_KEY = "helix.nav.mode";
/** A ?nav= opened on the Login screen, held for whoever signs in next (consumed at that sign-in). */
const NAV_PENDING_KEY = "helix.nav.mode.next";
/** The "All screens" panel beside the rail, pinned open or not (a UI preference, identity-free). Unpinned, the panel
 *  is a flyout that opens from the rail and closes on a choice; pinned, it stays beside the page in both modes. */
const NAV_PANEL_PIN_KEY = "helix.nav.panelPinned";
function readNavModes(): Record<string, NavMode> {
  try {
    const v = JSON.parse(localStorage.getItem(NAV_MODE_KEY) ?? "{}");
    if (!v || typeof v !== "object" || Array.isArray(v)) return {};
    return Object.fromEntries(Object.entries(v).filter(([a, m]) => !!a && isNavMode(m))) as Record<string, NavMode>;
  } catch { return {}; }
}
const writeNavModes = (m: Record<string, NavMode>) => lsSet(NAV_MODE_KEY, JSON.stringify(m));
/**
 * The `?nav=case|modules` boot override (like the legacy ?token=): read once, then stripped from the URL
 * with replaceState (the hash route is kept). It exists for e2e and demos.
 */
let navOverride: { v: NavMode | null } | null = null;   // read once per page load (StrictMode re-runs initialisers)
function takeNavOverride(): NavMode | null {
  if (navOverride) return navOverride.v;
  navOverride = { v: readNavOverride() };
  return navOverride.v;
}
function readNavOverride(): NavMode | null {
  try {
    const params = new URLSearchParams(window.location.search);
    const v = params.get("nav");
    if (v == null) return null;
    params.delete("nav");
    const qs = params.toString();
    window.history.replaceState(window.history.state, "", window.location.pathname + (qs ? `?${qs}` : "") + window.location.hash);
    return isNavMode(v) ? v : null;
  } catch { return null; }
}

/** The external portal token from #/portal?token=… or the legacy ?token=, else null. */
function detectPortalToken(): string | null {
  try {
    const h = parseHash(window.location.hash);
    if (h?.view === "portal" && h.token) {
      // Bridge for the current Portal (which reads ?token= / #token=): normalise to the legacy form.
      window.history.replaceState(null, "", `${window.location.pathname}?token=${encodeURIComponent(h.token)}#/portal`);
      return h.token;
    }
    const legacy = new URLSearchParams(window.location.search).get("token");
    if (legacy) return legacy;
  } catch { /* ignore */ }
  return null;
}

/**
 * `alias`: the key the hash named when the view was resolved from it — a workbench alias (#/wb-…) or a retired stage
 * hub (#/stage-…).
 */
type BootRoute = { view: string; unknownKey?: string; ref?: string; filter?: string; focus?: string; cp?: string; alias?: string };

/** True for a route key that only ever resolves to another screen: a workbench alias or a retired stage hub. */
const isRedirectKey = (key: string | null | undefined): key is string => !!key && (isWorkbenchKey(key) || isHubKey(key));

/**
 * The canonical screen a redirect key opens under `can`: a workbench alias → the reader's tab of it (workbenches.ts
 * aliasTarget); a retired `#/stage-<x>` hub → that stage's landing, else its first tab the reader can open
 * (case-stages.ts hubRedirect). Undefined for any other key. The shell then REPLACES the URL with the screen's own
 * route, so neither an alias nor a hub ever enters the history.
 */
function redirectTarget(key: string, can: (k: string) => boolean): string | undefined {
  if (isWorkbenchKey(key)) return aliasTarget(key, can, lastTab(key));
  if (isHubKey(key)) return hubRedirect(key, can);
  return undefined;
}

/**
 * The scope a boot-time alias resolves under: the stored identity against the role-scope FALLBACK map (the
 * ROLE_WORKSPACE master is not read yet; the shell's scope guard re-resolves the alias once it is).
 */
function bootCanOpen(): (key: string) => boolean {
  let roles: string[] = [];
  const id = sessionIdentity();
  roles = id.roles;
  const workspace = resolveWorkspace(id.actor, roles, {});
  return (key) => canOpen(key, { aiEnabled: {}, workspace });
}

/** The route on load: the URL hash wins over localStorage; a filter-shaped stored ref is dropped. */
function bootRoute(): BootRoute {
  let storedRef = sessionGet(REF_KEY) || undefined;
  if (isFilterShaped(storedRef)) { sessionDel(REF_KEY); storedRef = undefined; }
  const storedCp = sessionGet(CP_KEY) || undefined;
  const h = parseHash(window.location.hash);
  if (h) {
    let ref = h.ref;
    let filter = h.filter;
    if (isFilterShaped(ref)) { filter = filter ?? ref; ref = undefined; }
    // A workbench alias opens the reader's tab of it, a retired stage hub its stage's landing; the URL-sync effect
    // then REPLACES the hash with that screen's route.
    const alias = isRedirectKey(h.view) ? h.view : undefined;
    const target = alias ? redirectTarget(alias, bootCanOpen()) ?? h.view : h.view;
    const known = isScreen(target);
    return {
      view: known ? target : "notfound", unknownKey: known ? undefined : h.view,
      ref: ref ?? storedRef, filter, focus: h.focus, cp: h.cp ?? storedCp, alias,
    };
  }
  // A view stored before the hubs were retired (helix.view = stage-…) reopens at that stage's landing.
  const storedRaw = sessionGet(VIEW_KEY, "dashboard");
  const stored = isHubKey(storedRaw) ? redirectTarget(storedRaw, bootCanOpen()) ?? "dashboard" : storedRaw;
  const view = isScreen(stored) && stored !== "portal" && stored !== "notfound" ? stored : "dashboard";
  return { view, ref: storedRef, cp: storedCp };
}

/** The minimal external shell: the token is the only credential; no internal identity at all. */
function PortalShell({ token }: { token: string }) {
  const [msg, setMsg] = useState<ToastMsg | null>(null);
  const notify = useCallback((text: string, kind?: NotifyKind) => {
    const k = toastKind(kind);
    setMsg({ text, kind: k, err: k === "err" });
  }, []);
  const ctx = useMemo<AppCtx>(() => ({
    actor: "", roles: [], notify, nav: () => {}, aiEnabled: {}, view: "portal", focusSeq: 0,
    setDeal: () => {}, setCounterparty: () => {}, setFilter: () => {}, consumeFocus: () => {},
    refreshAi: async () => {}, recentDeals: [], registerDealBar: () => () => {}, dealBarMounted: false,
  }), [notify]);
  return (
    <AppContext.Provider value={ctx}>
      <div className="portal-external">
        <PortalScreen external token={token} />
      </div>
      <ConfirmHost />
      {/* ui-contract: allow local-toast — the portal shell's single toast (it has no internal shell) */}
      <Toast msg={msg} onClose={() => setMsg(null)} />
    </AppContext.Provider>
  );
}

export default function App() {
  const [portalToken] = useState<string | null>(() => detectPortalToken());
  // A link pasted into an already-open tab switches shells with a reload (the shells never mix).
  useEffect(() => {
    const onHash = () => {
      const h = parseHash(window.location.hash);
      const wantsPortal = !!(h?.view === "portal" && h.token) || new URLSearchParams(window.location.search).has("token");
      if (wantsPortal !== !!portalToken) window.location.reload();
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [portalToken]);
  if (portalToken) return <PortalShell token={portalToken} />;
  return <InternalApp />;
}

function InternalApp() {
  const boot = useMemo(bootRoute, []);
  // ?nav= applies at once: saved as the signed-in actor's choice, or — on the Login screen — held for the
  // next actor who signs in (pendingNav, applied in onLogin).
  const pendingNav = useRef<NavMode | null>(null);
  const [navChoices, setNavChoices] = useState<Record<string, NavMode>>(() => {
    const stored = readNavModes();
    const o = takeNavOverride();
    if (!o) return stored;
    const who = sessionIdentity().actor;
    if (who && sessionToken()) { const next = { ...stored, [who]: o }; writeNavModes(next); return next; }
    // Held for the next sign-in — persisted, so a reload of the Login screen keeps it.
    pendingNav.current = o;
    lsSet(NAV_PENDING_KEY, o);
    return stored;
  });
  useState(() => { if (!pendingNav.current) { const p = lsGet(NAV_PENDING_KEY, ""); if (isNavMode(p)) pendingNav.current = p; } return 0; });
  const [view, setView] = useState(boot.view);
  const [unknownKey, setUnknownKey] = useState<string | undefined>(boot.unknownKey);
  const [ref, setRef] = useState<string | undefined>(boot.ref);
  const [filter, setFilterState] = useState<string | undefined>(boot.filter);
  const [focus, setFocus] = useState<string | undefined>(boot.focus);
  const [focusSeq, setFocusSeq] = useState(boot.focus ? 1 : 0);
  const [cp, setCp] = useState<string | undefined>(boot.cp);
  // Mirror of the active deal for the stable nav/setDeal callbacks: a CHANGE of deal clears an
  // explicit counterparty (unless the same call names one), so counterparty-scoped screens
  // re-derive it from the new deal instead of silently keeping the previous deal's borrower.
  const refNow = useRef<string | undefined>(boot.ref);
  refNow.current = ref;
  // The identity's scope for the stable nav() guard (set once the workspace resolves, below).
  const scopeRef = useRef<Pick<AppCtx, "aiEnabled"> & { workspace?: Workspace }>({ aiEnabled: {} });
  // The redirect key the current view was resolved from (a #/wb-… alias or a retired #/stage-… hub), while it is still
  // that view: when the scope it was resolved under turns out not to open it (the ROLE_WORKSPACE master arrived), the
  // scope guard re-resolves the key instead of bouncing to the landing.
  const aliasRef = useRef<{ wb: string; view: string } | null>(boot.alias ? { wb: boot.alias, view: boot.view } : null);
  /** A redirect key → the canonical screen it opens under the CURRENT scope (redirectTarget). */
  const resolveAlias = useCallback((key: string): string | undefined =>
    redirectTarget(key, (k) => canOpen(k, scopeRef.current)), []);
  // Auth: token + logged-in identity, this TAB's (session.ts: memory + sessionStorage). Without a token the app
  // renders the Login screen. An older build's token in localStorage is removed on this first read, never adopted.
  const [token, setToken] = useState<string | null>(() => sessionToken());
  // No default identity — a fresh visit has NO actor until a real login sets the username.
  const [actor, setActor] = useState(() => (sessionToken() ? sessionIdentity().actor : ""));
  // The acting identity's roles (from the ACTOR_ROLE master, echoed at login).
  // Restored from this tab's session on reload so role-scope survives a refresh.
  const [roles, setRoles] = useState<string[]>(() => (sessionToken() ? sessionIdentity().roles : []));
  // Recent deals: the signed-in actor's own list (per actor, localStorage; the effect below keeps it).
  const [recentDeals, setRecentDeals] = useState<string[]>(() => recentDealsOf(actor, RECENT_MAX));
  // The api client reads the token from session.ts itself (restored there on the first read); it is never re-installed
  // from this state on render, so a token the gateway refused stays forgotten until a sign-in again.
  const [msg, setMsg] = useState<ToastMsg | null>(null);
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>(() => {
    try { return JSON.parse(lsGet(NAV_COLLAPSE_KEY, "{}")) as Record<string, boolean>; } catch { return {}; }
  });
  const [panelPinned, setPanelPinned] = useState(() => lsGet(NAV_PANEL_PIN_KEY, "0") === "1");
  const [panelOpen, setPanelOpen] = useState(false); // the All-screens flyout beside the rail
  const [navOpen, setNavOpen] = useState(false);   // mobile drawer
  const [cmdkOpen, setCmdkOpen] = useState(false); // ⌘K palette
  const [aiEnabled, setAiEnabled] = useState<Record<string, boolean>>({});
  const [llmProvider, setLlmProvider] = useState<string | null | undefined>(undefined);
  // Obligor name for the active deal — so the topbar chip reads "Acme Ltd · HLX-…" rather than a
  // bare reference. Best-effort; falls back to just the reference.
  const [dealName, setDealName] = useState<string | null>(null);
  // Config-driven role→workspace overrides from the ROLE_WORKSPACE master (generic master engine).
  // Empty until fetched; role-scope.ts falls back to its baked-in conservative map when empty.
  const [roleWorkspace, setRoleWorkspace] = useState<RoleWorkspaceMap>({});
  // DealContextBars currently mounted — the topbar hides its deal chip only while one is.
  const [dealBars, setDealBars] = useState(0);
  // The main content region, focused on view change so keyboard / screen-reader
  // users land on the freshly-rendered screen (skipped on first mount).
  const mainRef = useRef<HTMLElement>(null);
  const didMountRef = useRef(false);
  // Guards the one-shot boot token validation so it can never re-fire into a loop.
  const bootTokenCheckedRef = useRef(false);
  // The view the URL last reflected — a change pushes history, anything else replaces.
  const [hashSeq, setHashSeq] = useState(0);
  const lastUrlView = useRef<string | null>(null);

  const loadAi = useCallback(async () => {
    // Conservative fallback: if the call fails we treat every capability as enabled (matches the
    // server's TTL'd client fallback), so a brief config-service outage doesn't blank the UI.
    try {
      // A keyed query (query.ts): concurrent readers share one request; a refresh re-reads (staleTime 0).
      const m = await queryClient.fetchQuery({ queryKey: qk.aiCapabilities(), queryFn: () => governance.resolved(), staleTime: 0 });
      const out: Record<string, boolean> = {};
      for (const [k, v] of Object.entries(m.capabilities || {})) out[k] = (v as any).enabled !== false;
      setAiEnabled(out);
    } catch { setAiEnabled({}); }
  }, []);
  useEffect(() => { loadAi(); }, [loadAi]);

  // The configured LLM provider: the PageHeader AI lane reads "AI · ADVISORY" only when one is live.
  // It is NOT read once and trusted for the session: a provider switch must reach every AI lane
  // chip at once (a stale "AI · ADVISORY" after a switch to none is a false AI claim). So it is
  // re-read by ctx.refreshLlm() / ctx.refreshAi(), on the LLM_CHANGED_EVENT llm.saveConfig fires,
  // and when the window regains focus (another tab may have saved it).
  const llmSeq = useRef(0);
  const loadLlm = useCallback(async () => {
    const seq = ++llmSeq.current;
    try {
      const c = await queryClient.fetchQuery({ queryKey: qk.llmConfig(), queryFn: () => llm.getConfig(), staleTime: 0 });
      if (seq === llmSeq.current) setLlmProvider(c?.provider ? String(c.provider) : null);
    } catch {
      if (seq === llmSeq.current) setLlmProvider(null);
    }
  }, []);
  useEffect(() => { if (token) loadLlm(); }, [token, loadLlm]);
  // The bank's names for the platform's terms (Master Data → Nomenclature): loaded at sign-in and re-read when
  // the window regains focus (throttled), so a rename approved elsewhere reaches this screen without a reload.
  useNomenclature();
  useEffect(() => {
    if (!token) return;
    loadNomenclature(true);
    prefetchFieldPolicies();   // the governed forms' rules, so a form opens already governed
    const onFocus = () => { loadNomenclature(); refreshFieldPolicies(); };
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [token]);
  useEffect(() => {
    if (!token) return;
    const onChanged = (e: Event) => {
      const p = (e as CustomEvent<{ provider?: string | null }>).detail?.provider;
      // A save reports the provider it stored; take it at once, then confirm with a re-read.
      if (typeof p === "string" && p) { llmSeq.current++; setLlmProvider(p); }
      loadLlm();
    };
    // Focus / visibility re-reads are throttled — they are cheap GETs, but a focus storm is not useful.
    let last = Date.now();
    const onFocus = () => {
      if (document.visibilityState === "hidden" || Date.now() - last < 15000) return;
      last = Date.now();
      loadLlm();
      loadAi();
    };
    window.addEventListener(LLM_CHANGED_EVENT, onChanged);
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onFocus);
    return () => {
      window.removeEventListener(LLM_CHANGED_EVENT, onChanged);
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onFocus);
    };
  }, [token, loadLlm, loadAi]);
  /** refreshAi re-reads BOTH halves of the AI posture: the capability switches and the provider. */
  const refreshAi = useCallback(async () => { await Promise.all([loadAi(), loadLlm()]); }, [loadAi, loadLlm]);

  // Pull the config-driven role→workspace map (ROLE_WORKSPACE master) on boot.
  // Best-effort: any failure/empty simply leaves the baked-in fallback map in force.
  useEffect(() => {
    queryClient.fetchQuery({ queryKey: qk.roleWorkspace(), queryFn: () => masters.list("ROLE_WORKSPACE"), staleTime: 60_000 })
      .then((recs) => setRoleWorkspace(parseRoleWorkspaceMaster(recs)))
      .catch(() => setRoleWorkspace({}));
  }, []);

  // Validate a token restored from localStorage on boot, so a stale/expired token never
  // silently drops us into a "logged-in" shell (/auth/me): 401 → clear the session and render
  // Login; any other failure keeps the session, so a transient outage doesn't log the user out.
  useEffect(() => {
    if (bootTokenCheckedRef.current || !token) return;
    bootTokenCheckedRef.current = true;
    let alive = true;
    // The identity read, keyed by the actor (query.ts qk.whoami): never another person's cached answer.
    queryClient.fetchQuery({ queryKey: qk.whoami(actor), queryFn: () => auth.me(), staleTime: 60_000 }).catch((e: any) => {
      if (!alive || e?.status !== 401) return;
      clearSession();
      setAuthToken(null);
      setToken(null);
      setActor("");
      setRoles([]);
    });
    return () => { alive = false; };
  }, [token]);

  const notify = useCallback((text: string, kind?: NotifyKind) => {
    const k = toastKind(kind);
    setMsg({ text, kind: k, err: k === "err" });
  }, []);

  const nav = useCallback((target: string, r?: string, opts?: NavOpts) => {
    let rr = r;
    let o: NavOpts = opts ?? {};
    // Permanent guard (contract §2.5): a filter passed as the deal ref goes to the filter channel.
    if (rr !== undefined && isFilterShaped(rr)) {
      // eslint-disable-next-line no-console
      console.warn(`[ui-contract] nav("${target}", "${rr}") passed a filter as the deal ref — rerouted to opts.filter`);
      o = { ...o, filter: o.filter ?? rr };
      rr = undefined;
    }
    const scope = scopeRef.current;
    // A workbench (the tree, quick access, a palette row, helix:navigate with a wb- key) opens the reader's tab of
    // it — the canonical screen route, pushed like any other view change; the alias never enters the history.
    let v = target;
    const wb = workbenchMeta(target);
    if (wb) {
      if (workbenchTabs(wb, (k) => canOpen(k, scope)).length === 0) {
        notify(`${term(wb.label)}: none of its screens is in your role's scope`, "authority");
        return;
      }
      v = resolveAlias(wb.key) ?? wb.tabs[0].key;
    }
    // A retired stage hub (an old helix:navigate, a stored palette recent) opens its stage's landing for this reader.
    const hub = isHubKey(target) ? RETIRED_HUBS[target] : undefined;
    if (hub) {
      const entry = stageEntry(hub, (k) => canOpen(k, scope));
      if (!entry) {
        notify(`${term(stageLabel(hub))}: none of its screens is in your role's scope`, "authority");
        return;
      }
      v = entry;
    }
    const known = isScreen(v);
    // Role-scope / capability guard: an out-of-scope target (a palette recent, a bell item, a
    // helix:navigate) is REFUSED with the reason, never silently bounced to the landing screen.
    if (known && !canOpen(v, scope)) {
      const m = screenMeta(v);
      const capOff = !!(m?.wholeAi && m.aiCapability && scope.aiEnabled[m.aiCapability] === false);
      notify(cannotOpenReason(v, scope), capOff ? "capability" : "authority");
      return;
    }
    aliasRef.current = wb || hub ? { wb: target, view: v } : null;
    // replace: the URL-sync effect replaces the entry when the view it last reflected is the new view.
    if (o.replace) lastUrlView.current = known ? v : "notfound";
    setView(known ? v : "notfound");
    setUnknownKey(known ? undefined : v);
    if (rr !== undefined) {
      const next = rr || undefined;
      if (next !== refNow.current && o.cp === undefined) setCp(undefined);
      refNow.current = next;
      setRef(next);
    }
    setFilterState(o.filter || undefined);
    if (o.focus) { setFocus(o.focus); setFocusSeq((s) => s + 1); } else setFocus(undefined);
    if (o.cp !== undefined) setCp(o.cp || undefined);
    setNavOpen(false); // close the mobile drawer on navigation
    setPanelOpen(false); // and the All-screens flyout (a pinned panel stays: it is not a flyout)
  }, [notify, resolveAlias]);

  const setDeal = useCallback((r?: string) => {
    if (r && isFilterShaped(r)) {
      // eslint-disable-next-line no-console
      console.warn(`[ui-contract] setDeal("${r}") is a filter, not a deal — ignored`);
      return;
    }
    const next = r || undefined;
    if (next !== refNow.current) setCp(undefined);   // re-derive the counterparty from the new deal
    refNow.current = next;
    setRef(next);
    ensureDealInCache(r);
  }, []);
  const setCounterparty = useCallback((c?: string) => setCp(c || undefined), []);
  const setFilter = useCallback((f?: string) => setFilterState(f || undefined), []);
  const consumeFocus = useCallback(() => setFocus(undefined), []);
  const registerDealBar = useCallback(() => {
    setDealBars((n) => n + 1);
    return () => setDealBars((n) => Math.max(0, n - 1));
  }, []);

  // Nav-free entry point: a page without the nav prop (e.g. Rule Packs, CalibrationPreview's
  // openCalibrationPreview) dispatches `helix:navigate` with a view key — or {view, ref?, opts?}.
  useEffect(() => {
    const onNavigate = (e: Event) => {
      const d = (e as CustomEvent).detail;
      if (typeof d === "string" && d) nav(d);
      else if (d && typeof d === "object" && typeof d.view === "string") nav(d.view, d.ref, d.opts);
    };
    window.addEventListener("helix:navigate", onNavigate);
    return () => window.removeEventListener("helix:navigate", onNavigate);
  }, [nav]);

  // Back / Forward and a hand-edited hash re-apply the route (the hash is the source of truth).
  useEffect(() => {
    const onPop = () => {
      const h = parseHash(window.location.hash);
      if (!h) return;
      let rr = h.ref;
      let f = h.filter;
      if (isFilterShaped(rr)) { f = f ?? rr; rr = undefined; }
      // A typed or linked #/wb-… opens the reader's tab of it, a retired #/stage-… its stage's landing; the URL-sync
      // effect below REPLACES the hash.
      const alias = isRedirectKey(h.view) ? h.view : undefined;
      const target = alias ? resolveAlias(alias) ?? h.view : h.view;
      const known = isScreen(target);
      const v = known ? target : "notfound";
      aliasRef.current = alias ? { wb: alias, view: v } : null;
      lastUrlView.current = v; // the URL already shows this view — canonicalise with replace, never push
      setView(v);
      setUnknownKey(known ? undefined : h.view);
      if (rr) {
        if (rr !== refNow.current && !h.cp) setCp(undefined);
        refNow.current = rr;
        setRef(rr);
      }
      setFilterState(f);
      if (h.focus) { setFocus(h.focus); setFocusSeq((s) => s + 1); } else setFocus(undefined);
      if (h.cp) setCp(h.cp);
      // A hash that names the current view without its deal (#/risklab/<ref> -> #/risklab) changes no
      // state above, so the URL-sync effect would not re-run and the address bar would keep the
      // deal-less hash. Bump a counter so the effect canonicalises it (replace, never push).
      setHashSeq((n) => n + 1);
    };
    window.addEventListener("popstate", onPop);
    window.addEventListener("hashchange", onPop);
    return () => { window.removeEventListener("popstate", onPop); window.removeEventListener("hashchange", onPop); };
  }, [resolveAlias]);

  // Keep the URL in sync: push on a view change (so Back works), replace otherwise. Not while
  // logged out — the Login screen must not overwrite a deep link the user opened.
  useEffect(() => {
    if (!token) return;
    const urlView = view === "notfound" && unknownKey ? unknownKey : view;
    const ctxCp = screenMeta(view)?.context === "counterparty" ? cp : undefined;
    const hash = buildHash(urlView, ref, { filter, focus, cp: ctxCp });
    if (window.location.hash !== hash) {
      const url = window.location.pathname + window.location.search + hash;
      if (lastUrlView.current !== null && lastUrlView.current !== view) window.history.pushState(null, "", url);
      else window.history.replaceState(null, "", url);
    }
    lastUrlView.current = view;
  }, [token, view, unknownKey, ref, filter, focus, cp, hashSeq]);

  // Record recent deals (most recent first, max 8) in the signed-in actor's own list; another actor's sign-in reads
  // theirs (recent deals are per actor, never shown to the next person).
  useEffect(() => {
    if (!actor || !token) { setRecentDeals([]); return; }
    const prev = recentDealsOf(actor, RECENT_MAX);
    if (!ref || prev[0] === ref) { setRecentDeals(prev); return; }
    const next = [ref, ...prev.filter((r) => r !== ref)].slice(0, RECENT_MAX);
    writeRecentDeals(actor, next);
    setRecentDeals(next);
  }, [ref, actor, token]);

  const onLogin = useCallback((tok: string, who: string, _displayName?: string, rolesArg: string[] = []) => {
    // A new identity: no answer cached before it (pre-sign-in reads, another person's) is served to it.
    void resetForIdentity();
    setAuthToken(tok);
    setToken(tok);
    setActor(who);
    setRoles(rolesArg);
    setSessionIdentity(who, rolesArg);
    // A ?nav= opened on the Login screen is the choice of whoever signs in next (and only theirs).
    let choices = navChoices;
    if (pendingNav.current) {
      choices = { ...readNavModes(), [who]: pendingNav.current };
      pendingNav.current = null;
      lsDel(NAV_PENDING_KEY);
      writeNavModes(choices);
      setNavChoices(choices);
    }
    // A role-scoped (non-see-all) identity lands on its workspace landing — UNLESS the user opened
    // a deep link that is in scope (critic correction 2): then they land exactly where it points.
    // In CASE navigation every identity (see-all included) lands on its case landing (My Workspace by
    // default) when no hash route was opened; module navigation keeps today's landing.
    const ws = resolveWorkspace(who, rolesArg, roleWorkspace);
    const mode = resolveNavMode(who, rolesArg, roleWorkspace, choices[who]).mode;
    const h = parseHash(window.location.hash);
    // A workbench alias (or a retired stage hub) opened on the Login screen resolves under the identity that signed in
    // (the boot resolved it before anyone had); the deep-link rules below then apply to the screen it opens.
    const can = (k: string) => canOpen(k, { aiEnabled: scopeRef.current.aiEnabled, workspace: ws });
    let hv = h?.view;
    if (isRedirectKey(hv)) {
      const tab = redirectTarget(hv, can);
      if (tab) { aliasRef.current = { wb: hv, view: tab }; setView(tab); setUnknownKey(undefined); hv = tab; }
    }
    // A landing a ROLE_WORKSPACE record names as a retired hub (caseLanding "stage-request") opens that stage's landing.
    const land = (v: string) => (isRedirectKey(v) ? redirectTarget(v, can) ?? "home" : v);
    const m = hv && isScreen(hv) ? screenMeta(hv) : undefined;
    if (mode === "case") {
      if (!m) { setView(land(ws.caseLanding)); return; }
      if (!ws.seeAll && m.nav && !isNavItemInScope(ws, m.scopeGroup, m.key)) setView(land(ws.caseLanding));
      return;
    }
    if (ws.seeAll) return;
    if (!m) { setView(land(ws.landing)); return; }
    if (m.nav && !isNavItemInScope(ws, m.scopeGroup, m.key)) setView(land(ws.landing));
  }, [roleWorkspace, navChoices]);
  // ---- a refused session (ENG-06): the gateway answered 401 to this tab's bearer on a normal call. The sign-in-again
  // dialog opens OVER the current page — the page, its state and any unsent form input stay; nothing reloads.
  const [refused, setRefused] = useState(false);
  useEffect(() => {
    const onRefused = () => setRefused(true);
    window.addEventListener(SESSION_REFUSED_EVENT, onRefused);
    return () => window.removeEventListener(SESSION_REFUSED_EVENT, onRefused);
  }, []);
  const actorNow = useRef(actor);
  actorNow.current = actor;
  const onSignedInAgain = useCallback((tok: string, who: string, _displayName?: string, rolesArg: string[] = []) => {
    if (who !== actorNow.current) {
      // Someone else signed in: the page on screen is the previous person's work, so it is not handed over. The tab
      // starts clean as the new person (their landing), with nothing cached from the previous one.
      clearSession();
      setAuthToken(tok);
      setSessionIdentity(who, rolesArg);
      void resetForIdentity();
      try { window.history.replaceState(null, "", window.location.pathname); } catch { /* ignore */ }
      window.location.reload();
      return;
    }
    setAuthToken(tok);
    setToken(tok);
    setRoles(rolesArg);
    setSessionIdentity(who, rolesArg);
    setRefused(false);
    // Every query re-reads under the new token (the refused ones included); the shell's own reads too.
    void refetchAfterSignIn();
    void refreshAi();
    loadNomenclature(true);
  }, [refreshAi]);

  const onLogout = useCallback(async () => {
    // Full teardown of THIS tab's session: tell the gateway (POST /auth/logout with the bearer, best effort — whatever
    // it answers, the tab forgets the token), drop this tab's session keys (sessionStorage; localStorage and every
    // other tab are untouched), reset the api client + all in-memory identity state, clear the URL hash so the next
    // person does not land on this user's deal, then hard-reload so no stale component/context survives.
    await auth.logout();
    setAuthToken(null);
    setToken(null);
    setActor("");
    setRoles([]);
    setView("dashboard");
    setRef(undefined);
    try { window.history.replaceState(null, "", window.location.pathname); } catch { /* ignore */ }
    window.location.reload();
  }, []);
  // The screens panel lists workbenches by tier: a tier opens by default when it is the home tier or holds the open
  // screen's workbench; any other default is collapsed (the person's own choice per tier wins).
  const currentWb: Workbench | undefined = workbenchOf(view);
  const currentTier = currentWb?.tier;
  const isGroupCollapsed = useCallback(
    (title: string) => collapsed[title] ?? !(title === HOME_TIER || title === currentTier),
    [collapsed, currentTier],
  );
  const toggleGroup = useCallback(
    (title: string) => setCollapsed((c) => ({ ...c, [title]: !(c[title] ?? !(title === HOME_TIER || title === currentTier)) })),
    [currentTier],
  );

  // Prefetch the CODE_VALUE catalogue once so dropdowns paint immediately.
  useEffect(() => { prefetchAllCodes(); }, []);

  // Persist UI state so a reload lands you where you left off (the URL hash still wins).
  useEffect(() => { if (view !== "notfound" && view !== "portal") sessionSet(VIEW_KEY, view); }, [view]);
  // The tab last used in each workbench: where #/wb-<key> (the tree, quick access, a palette workbench row) reopens it.
  useEffect(() => { if (token) rememberTab(view); }, [view, token]);
  useEffect(() => { sessionSet(REF_KEY, ref ?? ""); }, [ref]);
  useEffect(() => { sessionSet(CP_KEY, cp ?? ""); }, [cp]);
  // Resolve the active deal's counterparty name for the topbar chip (best-effort).
  useEffect(() => {
    let alive = true;
    setDealName(null);
    if (ref && token) {
      // ui-contract: allow optional-read — topbar chip enrichment; degrades to the bare reference
      origination.get(ref).then((d: any) => { if (alive) setDealName(d?.counterpartyName ?? null); }).catch(() => {});
    }
    return () => { alive = false; };
  }, [ref, token]);
  useEffect(() => { if (token) setSessionIdentity(actor, roles); }, [token, actor, roles]);
  useEffect(() => { lsSet(NAV_COLLAPSE_KEY, JSON.stringify(collapsed)); }, [collapsed]);
  useEffect(() => { lsSet(NAV_PANEL_PIN_KEY, panelPinned ? "1" : "0"); }, [panelPinned]);

  // Global ⌘K / Ctrl-K to open the command palette.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdkOpen((o) => !o);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // The mobile drawer behaves as a modal while open: focus moves to the active nav item, Tab
  // stays inside it, and Escape closes it and returns focus to the hamburger (§14). Closed, it is
  // visibility:hidden (styles.css), so its off-screen links leave the tab order.
  const hamburgerRef = useRef<HTMLButtonElement>(null);
  const sidebarRef = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!navOpen) return;
    const hb = hamburgerRef.current, side = sidebarRef.current;
    if (!hb || !side || getComputedStyle(hb).display === "none") return;
    const initial = side.querySelector<HTMLElement>(".nav-item.active") ?? side.querySelector<HTMLElement>(".nav-item, .nav-group-title");
    return trapDialog(side, () => { setNavOpen(false); hamburgerRef.current?.focus(); }, { initial });
  }, [navOpen]);

  // On view change, move focus to the main region (skipped on first mount; preventScroll).
  useEffect(() => {
    if (!didMountRef.current) { didMountRef.current = true; return; }
    mainRef.current?.focus({ preventScroll: true });
  }, [view]);

  // Resolve the effective role workspace (nav scope + landing). Default-permissive.
  const workspace = useMemo(
    () => resolveWorkspace(actor, roles, roleWorkspace),
    [actor, roles, roleWorkspace],
  );
  scopeRef.current = { aiEnabled, workspace };
  const canOpenView = useCallback((v: string) => canOpen(v, { aiEnabled, workspace }), [aiEnabled, workspace]);

  // Guard: a role-scoped user on a nav screen outside their scope bounces to their landing. Never
  // fires for see-all identities; always-allowed screens (scopeGroup Overview) and non-nav routes
  // (portal, notfound) are never bounced. It also re-runs on hashSeq: one hash navigation fires popstate AND
  // hashchange, and the second event re-sets the out-of-scope view in the same batch as the bounce, so `view`
  // alone never changes and the screen rendered for a viewer whose scope excludes it (sweep S0).
  useEffect(() => {
    if (workspace.seeAll) return;
    const m = screenMeta(view);
    if (!m || !m.nav) return;
    if (!isNavItemInScope(workspace, m.scopeGroup, view)) {
      // A view resolved from a workbench alias under a scope that was not yet final (the boot reads the role-scope
      // fallback before the ROLE_WORKSPACE master arrives) re-resolves the alias under this scope first: the reader
      // lands on a tab of that workbench they CAN open. Only when there is none does the bounce below apply.
      const alias = aliasRef.current;
      const retry = alias && alias.view === view ? resolveAlias(alias.wb) : undefined;
      if (retry && retry !== view && canOpenView(retry)) {
        aliasRef.current = { wb: alias!.wb, view: retry };
        lastUrlView.current = retry;   // replace, never a Back target
        setView(retry);
        return;
      }
      // The bounce REPLACES the out-of-scope entry (never a Back target) and drops its filter/focus. A landing a
      // ROLE_WORKSPACE record names as a redirect key (a retired stage hub) opens the screen it redirects to.
      const landing = isRedirectKey(workspace.landing) ? resolveAlias(workspace.landing) ?? "home" : workspace.landing;
      lastUrlView.current = landing;
      setView(landing);
      setFilterState(undefined);
      setFocus(undefined);
    }
  }, [workspace, view, hashSeq, resolveAlias, canOpenView]);

  // ---- navigation mode (contract §2.7): explicit per-actor choice > ROLE_WORKSPACE navMode > lane default
  const navRes = useMemo(() => resolveNavMode(actor, roles, roleWorkspace, actor ? navChoices[actor] : undefined),
    [actor, roles, roleWorkspace, navChoices]);
  const navMode: NavMode = navRes.mode;
  const setNavMode = useCallback((m: NavMode) => {
    if (!actor) return;
    setNavChoices((c) => { const next = { ...c, [actor]: m }; writeNavModes(next); return next; });
  }, [actor]);
  const resetNavMode = useCallback(() => {
    if (!actor) return;
    setNavChoices((c) => { const next = { ...c }; delete next[actor]; writeNavModes(next); return next; });
  }, [actor]);

  // ---- the ONE case state (case-state.ts): active only for a deal in case navigation. In module navigation it reads
  // nothing, so module-mode network traffic is unchanged (the stage hubs that once framed a module-mode route are
  // retired).
  const caseActive = !!token && !!ref && navMode === "case";
  const caseState = useCaseState(ref, { active: caseActive });
  const journey = journeyOf(view);
  const caseDealRow = caseState?.ref === ref ? caseState?.deal : null;
  // Counterparty screens frame only when ctx.cp is unset or IS the deal's counterparty (contract §2.3);
  // while the deal row is still loading and ctx.cp is explicit the comparison cannot be made: no frame yet.
  const cpMatches = screenMeta(view)?.context !== "counterparty" || !cp
    || (!!caseDealRow && cp === String(caseDealRow.counterpartyRef ?? ""));
  const framed = !!ref && view !== "notfound" && view !== "portal"
    && navMode === "case" && isStageKey(journey) && cpMatches;
  // A case-wide screen (the Deal file, Workflow & SLA, Notings) keeps the last concrete stage framed (written after
  // render, never during it).
  const caseStageRef = useRef<StageKey | null>(null);
  useEffect(() => {
    if (framed && !CASE_WIDE.has(view)) { const s = stageOf(view); if (s) caseStageRef.current = s; }
  }, [view, framed]);
  const frameStage: StageKey = (CASE_WIDE.has(view) ? caseStageRef.current ?? caseState?.state.active : stageOf(view))
    ?? caseState?.state.active ?? "request";
  const frameValue = useMemo<CaseFrameValue | null>(
    () => (framed && ref ? { ref, stage: frameStage, view, state: caseState } : null),
    [framed, ref, frameStage, view, caseState]);

  // ---- open a deal as a CASE (docs/NAV-REDESIGN.md §2.3; docs/WORKBENCH-IA-PLAN.md §5). Module mode: its Deal
  // Workspace. Case mode: the case at its ACTIVE stage — the stage the case rules derive (caseState.state.active),
  // never one guessed from the deal status — on that stage's landing, or on the tab its next action targets when that
  // is one of the active stage's tabs the reader can open (case-frame caseOpenTarget). Until that state has loaded the
  // case opens on the first stage's landing; then, if the target is another screen, one jump that REPLACES the history
  // entry (Back returns to the list, not to the intermediate screen).
  const [openAtActive, setOpenAtActive] = useState<{ ref: string; view: string } | null>(null);
  // Read through a ref: openCase sits on the app context, which must not change identity on every case-state update.
  const caseStateRef = useRef(caseState);
  caseStateRef.current = caseState;
  const openCase = useCallback((r: string) => {
    if (!r) return;
    if (navMode !== "case") { nav("workspace", r); return; }
    const cs = caseStateRef.current;
    const can = (k: string) => canOpen(k, scopeRef.current);
    if (cs && cs.ref === r && !cs.loading) { const t = caseOpenTarget(cs, can); nav(t.view, r, t.opts); return; }
    const first = caseOpenTarget(null, can);
    setOpenAtActive({ ref: r, view: first.view });
    nav(first.view, r, first.opts);
  }, [navMode, nav]);
  useEffect(() => {
    if (!openAtActive) return;
    // The user moved on before the case state arrived (another screen, another deal, or another stage picked
    // on the bar): the jump is dropped, never forced on them.
    if (ref !== openAtActive.ref || view !== openAtActive.view) { setOpenAtActive(null); return; }
    if (!caseState || caseState.ref !== openAtActive.ref || caseState.loading) return;
    setOpenAtActive(null);
    const target = caseOpenTarget(caseState, canOpenView);
    if (target.view !== view) nav(target.view, openAtActive.ref, { ...target.opts, replace: true });
  }, [openAtActive, ref, view, caseState, nav, canOpenView]);

  const ctx = useMemo<AppCtx>(() => ({
    actor, roles, notify, nav, aiEnabled, ref,
    view, filter, focus, focusSeq, cp,
    setDeal, setCounterparty, setFilter, consumeFocus, refreshAi, refreshLlm: loadLlm,
    llmProvider, recentDeals, workspace, registerDealBar, dealBarMounted: dealBars > 0,
    navMode, navModeSource: navRes.source, setNavMode, resetNavMode, openCase,
  }), [actor, roles, notify, nav, aiEnabled, ref, view, filter, focus, focusSeq, cp, setDeal, setCounterparty,
       setFilter, consumeFocus, refreshAi, loadLlm, llmProvider, recentDeals, workspace, registerDealBar, dealBars,
       navMode, navRes.source, setNavMode, resetNavMode, openCase]);

  const meta: ScreenMeta | undefined = screenMeta(view);
  // The compact active-deal chip: shown while a deal is active and NO DealContextBar is on screen
  // (critic correction 13 — record screens without a deal bar keep the chip). The case head registers as
  // the deal bar, so a framed view hides it; elsewhere in case mode it opens the case where openCase would: its
  // active stage's landing (or the tab its next action targets there).
  const showDealChip = !!ref && dealBars === 0 && view !== "workspace";
  const chip = navMode === "case"
    ? caseOpenTarget(caseState && caseState.ref === ref && !caseState.loading ? caseState : null, canOpenView)
    : { view: "workspace", opts: undefined };
  const chipTarget = chip.view;

  // Quick access (docs/NAV-REDESIGN.md §2.1): the workbenches of the screens the held roles use every day, above the
  // case and the full index. A shortcut only: the role's screens are filtered by canOpen exactly like the tree, THEN
  // mapped to their workbenches (deduplicated, order kept) and capped, so a shortcut never widens what the reader
  // may open. Each opens at the tab last used there, else at the role's own screen (workbenches.ts shortcutTarget).
  const quick = useMemo(
    () => workbenchShortcuts(quickAccessKeys(actor, roles).filter((k) => k !== "home" && canOpenView(k))).slice(0, QUICK_ACCESS_MAX),
    [actor, roles, canOpenView]);
  // "+ New deal" for the holders of an originating role (ProtectedAction.ORIGINATE) — a hint; the server decides.
  const showNewDeal = mayOriginate(roles) && canOpenView("deals");
  // "All screens" (docs/NAV-REDESIGN.md §2.5): the full index lives in a panel beside the rail — a flyout that opens
  // from the rail and closes on a choice, Escape or a click outside, unless the person pinned it open. The rail's All
  // screens item is current while the open screen lives only in the index (not My Workspace, a quick-access workbench
  // or a framed case screen), so the rail always says where you are without the panel opening by itself.
  const allModulesOpen = panelPinned || panelOpen;
  const shownOnRail = view === "home" || quick.some((q) => q.wb.key === currentWb?.key) || framed;
  const indexCurrent = !shownOnRail && view !== "notfound";
  const toggleAllModules = () => {
    if (panelPinned) return;
    setPanelOpen((o) => !o);
  };
  useEffect(() => {
    if (!panelOpen || panelPinned) return;
    const onDown = (e: MouseEvent) => { if (!sidebarRef.current?.contains(e.target as Node)) setPanelOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setPanelOpen(false); };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDown); document.removeEventListener("keydown", onKey); };
  }, [panelOpen, panelPinned]);
  // The browser tab names the open screen (the registry label, in the bank's own nomenclature).
  const nomVersion = useNomenclature();
  useEffect(() => {
    try {
      document.title = !token ? "Sign in · Helix"
        : view === "notfound" ? "Screen not found · Helix"
          : meta?.label ? `${term(meta.label)} · Helix` : "Helix";
    } catch { /* no document */ }
  }, [token, view, meta?.label, nomVersion]);
  // The command palette over TABS (workbenches.ts paletteEntries): the sixteen workbenches (their alias), every screen
  // as "<Workbench> › <Tab>" at its canonical route, and Credit Intel under Assistant — in the bank's nomenclature. A
  // workbench row is offered when any of its tabs opens for this reader. (The retired stage hubs are no rows: no
  // registry entry is in a "Case" group any more.)
  const paletteRows = useMemo(() => paletteEntries(SCREENS, { label: term }),
    [nomVersion]); // eslint-disable-line react-hooks/exhaustive-deps
  const canOpenTarget = useCallback((v: string) => (isWorkbenchKey(v) ? workbenchTabs(v, canOpenView).length > 0 : canOpenView(v)),
    [canOpenView]);
  // The Credit Intel launcher lives in the top bar (a portal target the dock renders its launcher into).
  const [intelSlot, setIntelSlot] = useState<HTMLElement | null>(null);
  // Signed in: warm the page chunks while idle (see warmPageChunks).
  useEffect(() => { if (token) warmPageChunks(); }, [token]);

  // No token → the front door. Everything behind it requires a verified identity.
  if (!token) return <Login onLogin={onLogin} />;

  const renderPage = () => {
    if (view === "workspace") {
      if (ref) return <DealWorkspace reference={ref} />;
      return (
        <div className="grid">
          <PageHeader lanes={["ai", "human", "det"]} context="deal" />
          <RequireDeal sub="Pick a deal in the Deal picker above to open its case file.">{() => null}</RequireDeal>
        </div>
      );
    }
    if (view === "notfound" || !ROUTES[view]) {
      return (
        <div className="grid">
          <PageHeader lanes={[]} />
          <EmptyState glyph="?" title={unknownKey ? `No screen called “${unknownKey}”` : "Screen not found"}
            sub="The link names a screen that does not exist. Use the navigation or search (⌘K) to find the screen you need."
            action={<NavLink to="home" kind="button">Go to My Workspace</NavLink>} />
        </div>
      );
    }
    if (view === "portal") return <PortalScreen />;
    return ROUTES[view]();
  };
  /** A split-pane workbench's second pane renders its tab's page by key (workbench-split.tsx); only routed screens. */
  const renderPane = (key: string) => ROUTES[key]?.() ?? null;
  /**
   * The frame wrapper is ALWAYS mounted (contract §2.7): CaseFrame returns [frame head | null, page], so
   * the page keeps one tree position and turning the frame on or off never remounts it. Unframed, the
   * wrapper adds no DOM node — module mode renders exactly as before.
   *
   * Beside it, slot 0 holds the workbench tab strip in MODULE navigation (a view that is a workbench tab and is
   * not framed), else null; the frame wrapper stays slot 1 either way, so the strip appearing or going never
   * remounts the page, and the page keeps its own single PageHeader. Case navigation renders no strip: the case
   * frame owns that mode. The Suspense boundary holds the page area while a page's chunk loads; the frame head
   * and the strip stay painted above it.
   *
   * Inside the frame wrapper, WorkbenchPanes (workbench-split.tsx) holds the page area in BOTH modes: on a tab of a
   * split-pane workbench it adds the "Side by side" toolbar and a second pane (its own Suspense, same fallback) beside
   * the routed page, which keeps its tree position — so side by side on or off never remounts it; on any other
   * screen it renders the page exactly as before.
   */
  const showWorkbenchTabs = !framed && !!currentWb;
  const renderView = () => (
    <CaseFrameContext.Provider value={frameValue}>
      {showWorkbenchTabs ? <WorkbenchTabs view={view} /> : null}
      <CaseFrame>
        <WorkbenchPanes view={view} renderScreen={renderPane} fallback={<PageLoading />}>
          <Suspense key={view} fallback={<PageLoading />}>{renderPage()}</Suspense>
        </WorkbenchPanes>
      </CaseFrame>
    </CaseFrameContext.Provider>
  );

  /**
   * The screens panel's index (both modes): the sixteen workbenches grouped by tier (workbenches.ts), each listed
   * when the reader can open at least one of its tabs — canOpen per TAB: it hides only a WHOLLY-AI screen when its
   * capability is off (critic 18) plus the role scope on each screen's LEGACY scopeGroup, so a workbench never
   * reaches a screen the reader's scope excludes. A click opens the workbench's alias (#/wb-<key>), which the shell
   * resolves to the reader's tab of it. `data-tabs` states the tabs the item reaches for this reader.
   */
  const moduleTree = () => workbenchesByTier(canOpenView).map(({ tier, items }) => {
    const groupCollapsed = isGroupCollapsed(tier);
    const groupId = `navgrp-${tier.replace(/[^a-z0-9]+/gi, "-").toLowerCase()}`;
    return (
      <div key={tier} className={`nav-group${groupCollapsed ? " collapsed" : ""}`} data-tier={tier}>
        <button
          className="nav-group-title"
          onClick={() => toggleGroup(tier)}
          aria-expanded={!groupCollapsed}
          aria-controls={groupId}
        >
          <span>{term(tier)}</span>
          <span className="chev" aria-hidden="true">▾</span>
        </button>
        <div className="nav-group-items" id={groupId}>
          {items.map((wb) => {
            const label = term(wb.label);
            const active = currentWb?.key === wb.key;
            return (
              <a
                key={wb.key}
                href={aliasHash(wb.key, ref)}
                className={`nav-item nav-workbench${active ? " active" : ""}`}
                onClick={navClick(wb.key)}
                title={label}
                data-glyph={wb.label.charAt(0)}
                data-view={wb.key}
                data-workbench={wb.key}
                data-tabs={workbenchTabs(wb, canOpenView).map((t) => t.key).join(" ")}
                aria-current={active ? "page" : undefined}
              >
                <span className="dot" aria-hidden="true" /> <span className="nav-label">{label}</span>
              </a>
            );
          })}
        </div>
      </div>
    );
  });
  const homeMeta = screenMeta("home");
  // The sidebar foot's person: initials, and their roles in words ("CREDIT_OFFICER" → "Credit officer"; RM stays RM).
  const actorInitials = actor.split(/[^a-z0-9]+/i).filter(Boolean).slice(0, 2).map((w) => w.charAt(0).toUpperCase()).join("") || "?";
  const roleLine = roles.map((r) => (r.length <= 3 ? r.toUpperCase() : r.replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase()))).join(" · ");
  const navClick = (k: string) => (e: React.MouseEvent) => {
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    nav(k);
  };
  /** A rail item: an icon over its label. Quick access, My Workspace and New deal are ordinary nav items OUTSIDE any
   *  .nav-group, so the module index (the panel's tree) stays exactly the role's module list. */
  const railLink = (k: string, extra = "") => {
    const m = screenMeta(k);
    if (!m) return null;
    const label = term(m.label);
    return (
      <a key={k} href={buildHash(k, ref)} className={`nav-item rail-item${extra}${view === k ? " active" : ""}`}
        onClick={navClick(k)} title={label} data-glyph={label.charAt(0)} data-view={k} aria-current={view === k ? "page" : undefined}>
        <ShellIcon name={k} label={label} />
        <span className="nav-label">{label}</span>
      </a>
    );
  };
  /** A quick-access rail item: a workbench, drawn with the icon of the role's screen that named it. */
  const railWorkbench = (wb: Workbench, via: string) => {
    const label = term(wb.label);
    const target = shortcutTarget(wb, via, canOpenView, lastTab(wb.key));
    const active = currentWb?.key === wb.key;
    return (
      <a key={wb.key} href={buildHash(target, ref)} className={`nav-item rail-item nav-quick-item nav-workbench${active ? " active" : ""}`}
        onClick={navClick(target)} title={label} data-glyph={label.charAt(0)} data-view={wb.key} data-workbench={wb.key}
        data-tabs={workbenchTabs(wb, canOpenView).map((t) => t.key).join(" ")} aria-current={active ? "page" : undefined}>
        <ShellIcon name={via} label={label} />
        <span className="nav-label">{label}</span>
      </a>
    );
  };
  /** The quick-access block (both modes): the workbenches of the screens the held roles use every day. */
  const quickAccess = () => quick.length === 0 ? null : (
    <div className="nav-quick" role="group" aria-label="Quick access">
      <div className="nav-quick-title sr-only">Quick access</div>
      {quick.map((q) => railWorkbench(q.wb, q.via))}
    </div>
  );
  const panelShown = allModulesOpen || navOpen;

  return (
    <AppContext.Provider value={ctx}>
      <div className={`app rail-shell${navOpen ? " nav-open" : ""}${panelPinned ? " panel-pinned" : ""}${panelShown ? " panel-open" : ""}`}>
        <a href="#main" className="skip-link" onClick={(e) => { e.preventDefault(); mainRef.current?.focus(); }}>Skip to content</a>
        <div className="scrim" onClick={() => { setNavOpen(false); hamburgerRef.current?.focus(); }} />
        <aside className="sidebar" id="app-sidebar" ref={sidebarRef}>
          {/* The rail (docs/NAV-REDESIGN.md §2.5): New deal, My Workspace, the held roles' quick access and, at the
              foot, All screens — which opens the panel holding the Case section and the full module index. */}
          <div className="rail">
            <a className="brand rail-logo" href={buildHash("home", ref)} onClick={navClick("home")} aria-label="Helix — My Workspace" title="Helix">
              <span className="logo">H</span>
              <span className="brand-name"><b>Helix</b><small>Wholesale credit workspace</small></span>
            </a>
            <div className="rail-nav" role="navigation" aria-label="Primary">
              {showNewDeal && (
                <div className="nav-cta">
                  <button type="button" className="nav-new-deal rail-item" data-glyph="+"
                    title="Start a new deal: facility, collateral and purpose"
                    onClick={() => nav("deals", undefined, { focus: "create" })}>
                    <ShellIcon name="new-deal" /> <span className="nav-label">{term("New deal")}</span>
                  </button>
                </div>
              )}
              <div className="rail-label" aria-hidden="true">Workspace</div>
              {homeMeta && railLink("home", " nav-home")}
              {quickAccess()}
              <div className="rail-grow" />
              <button type="button" className={`nav-group-title nav-all-modules rail-item${indexCurrent ? " active" : ""}`}
                aria-expanded={allModulesOpen} aria-controls="nav-panel" onClick={toggleAllModules}
                title={panelPinned ? "All screens (pinned open)" : "All screens"}>
                <ShellIcon name="all-screens" />
                <span className="nav-label">All screens</span>
              </button>
            </div>
            {/* The sidebar foot keeps who is signed in, in which role, in view (the account menu is in the top bar). */}
            <div className="rail-foot">
              <div className="rail-who">
                <span className="avatar" aria-hidden="true">{actorInitials}</span>
                <span className="rail-who-text"><b className="mono">{actor}</b>{roles.length > 0 && <small>{roleLine}</small>}</span>
              </div>
            </div>
          </div>
          <div className="nav-panel" id="nav-panel" hidden={!panelShown}>
            <div className="nav-panel-head">
              <span className="nav-panel-title">{navMode === "case" ? "Case and screens" : "All screens"}</span>
              <button type="button" className="nav-panel-btn" aria-pressed={panelPinned}
                title={panelPinned ? "Unpin: close this panel after each choice" : "Pin this panel open"}
                aria-label={panelPinned ? "Unpin the screens panel" : "Pin the screens panel open"}
                onClick={() => { setPanelPinned((p) => !p); setPanelOpen(false); }}>
                <ShellIcon name="pin" />
              </button>
              {!panelPinned && (
                <button type="button" className="nav-panel-btn nav-panel-close" aria-label="Close the screens panel" title="Close"
                  onClick={() => { setPanelOpen(false); setNavOpen(false); }}>
                  <ShellIcon name="close" />
                </button>
              )}
            </div>
            <nav className="nav" aria-label="All screens" data-nav-mode={navMode}>
              {navMode === "case" && <CaseNavSection state={caseState} activeStage={framed ? frameStage : null} />}
              <div id="nav-all-modules-tree" className="nav-all-modules-tree">
                {moduleTree()}
              </div>
            </nav>
          </div>
          {/* On a phone / tablet the drawer carries the identity. */}
          <div className="nav-identity">
            <span className="ta-label">Signed in as</span> <b className="mono">{actor}</b>
            {roles.length > 0 && <div className="nav-identity-roles">{roles.map((r) => r.replace(/_/g, " ")).join(" · ")}</div>}
          </div>
        </aside>

        <main className="main" id="main" tabIndex={-1} ref={mainRef}>
          <header className="topbar">
            <div className="topbar-left">
              <button ref={hamburgerRef} className="hamburger" aria-label="Toggle navigation"
                aria-expanded={navOpen} aria-controls="app-sidebar" onClick={() => setNavOpen((o) => !o)}>≡</button>
              {/* Where you are: workspace › workbench › screen (the browser tab names the screen too). */}
              <nav className="crumb" aria-label="Where you are">
                <a href={buildHash("home", ref)} onClick={navClick("home")}>Workspace</a>
                {currentWb && view !== "home" && <><span className="crumb-sep" aria-hidden="true">›</span><span className="crumb-wb">{term(currentWb.label)}</span></>}
                {meta && view !== "home" && <><span className="crumb-sep" aria-hidden="true">›</span><strong>{term(meta.label)}</strong></>}
                {view === "home" && <><span className="crumb-sep" aria-hidden="true">›</span><strong>{term(screenMeta("home")?.label ?? "My Workspace")}</strong></>}
              </nav>
              <button type="button" className="topsearch" onClick={() => setCmdkOpen(true)} aria-label="Search screens, counterparties and deals">
                <ShellIcon name="search" />
                <span className="topsearch-label">{term("Search screens, counterparties, deals…")}</span>
                <kbd>⌘K</kbd>
              </button>
              {showDealChip && (
                <a className="deal-chip" href={buildHash(chipTarget, ref, chip.opts)}
                  title={navMode !== "case" ? `Open the deal workspace for ${ref}` : `Open the case ${ref} at its active stage`}
                  onClick={(e) => {
                    if (e.button !== 0 || e.metaKey || e.ctrlKey) return;
                    e.preventDefault();
                    if (navMode === "case") openCase(ref); else nav(chipTarget, ref);
                  }}>
                  <span className="ci-dot" aria-hidden="true" />
                  <span className="deal-chip-text">{dealName && <span className="deal-chip-name">{dealName} · </span>}<b className="ref">{ref}</b></span>
                  <span aria-hidden="true">→</span>
                </a>
              )}
            </div>
            <div className="topbar-right">
              {/* The shell carries no product slogans (docs/NAV-REDESIGN.md §2.4). The DEMO ENVIRONMENT notice is a pill
                  here (its gateway warning stays on the pill, in words); it renders nothing under the bank's IdP. */}
              <PostureChip />
              <span className="topbar-intel" ref={setIntelSlot} />
              <NotificationBell />
              <UserMenu actor={actor} roles={roles} navMode={navMode} explicit={navRes.source === "explicit"}
                setNavMode={setNavMode} resetNavMode={resetNavMode} onLogout={onLogout} />
            </div>
          </header>
          {/* The mode bar: what the data on screen is (Studio). It renders nothing under the bank's identity provider. */}
          <DemoBanner />
          <div className="content" data-view={view} data-case-state={caseActive ? "on" : undefined} data-framed={framed ? "on" : undefined}>
            {renderView()}
          </div>
        </main>
      </div>
      <CommandPalette open={cmdkOpen} onClose={() => setCmdkOpen(false)} screens={paletteRows} onPick={nav}
        canOpen={canOpenTarget} />
      {/* Credit Intel is the one wholly-AI capability (contract §3.7): its launcher follows the same
          gate as its nav entry, so switching `copilot` off on AI Governance removes it everywhere —
          not only from the sidebar. Hidden on the Credit Intel screen itself. */}
      {view !== "copilot" && canOpen("copilot", { aiEnabled, workspace }) && <CopilotDock reference={ref} launcherSlot={intelSlot} />}
      <ConfirmHost />
      {refused && (
        <Modal title="Your session has ended" dismissable={false} onClose={() => { /* not dismissable: sign in again or sign out */ }}
          sub="The gateway no longer accepts this tab's sign-in. Sign in again to carry on: this page and anything you have typed stay as they are."
          footer={<Button kind="subtle" onClick={() => { void onLogout(); }}>Sign out instead</Button>}>
          <div data-session-refused>
            <Login embedded actorHint={actor} onLogin={onSignedInAgain} />
          </div>
        </Modal>
      )}
      {/* ui-contract: allow local-toast — the shell's single toast; pages call ctx.notify */}
      <Toast msg={msg} onClose={() => setMsg(null)} />
    </AppContext.Provider>
  );
}
